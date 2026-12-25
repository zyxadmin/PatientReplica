"""Select original metadata. Never follow or return third-party download targets."""

import re
from datetime import date as calendar_date
from typing import Any, Literal

from app.core.exceptions import ApplicationError
from app.modules.literature.gateway import bad_response
from app.modules.literature.search_schema import Article, SearchCount


def _text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise bad_response()
    value.encode("utf-8")
    return value if value.strip() else None


def _object(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise bad_response()
    return value


def _flag(value: object) -> bool | None:
    return {"Y": True, "N": False}.get(value) if isinstance(value, str) else None


def _types(item: dict[str, Any]) -> list[str]:
    raw = _object(item.get("pubTypeList")).get("pubType")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise bad_response()
    result = []
    for value in raw:
        label = _text(value)
        if label and " ".join(label.split()).casefold() == "retracted publication":
            raise ApplicationError(502, "RETRACTION_CONFLICT", "来源包含已撤稿记录，请重新查询")
        if label:
            result.append(label)
    return result


def _precision(value: str | None) -> Literal["day", "month", "year", "unknown"]:
    if not value:
        return "unknown"
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            calendar_date.fromisoformat(value)
            return "day"
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
            calendar_date.fromisoformat(value + "-01")
            return "month"
        if re.fullmatch(r"[0-9]{4}", value):
            calendar_date(int(value), 1, 1)
            return "year"
    except ValueError:
        return "unknown"
    return "unknown"


def _article(item: dict[str, Any], count: SearchCount) -> Article:
    kinds = _types(item)
    source = _text(item.get("source"))
    identifier = _text(item.get("id"))
    landing = None
    if source == "MED" and identifier and re.fullmatch(r"[1-9][0-9]{0,18}", identifier):
        landing = "https://europepmc.org/article/MED/" + identifier
    journal = _object(_object(item.get("journalInfo")).get("journal"))
    date = _text(item.get("firstPublicationDate")) or _text(item.get("pubYear"))
    return Article(
        source_id=count.source_id,
        source_version=count.source_version,
        host=count.host,
        source=source,
        id=identifier,
        pmid=_text(item.get("pmid")),
        pmcid=_text(item.get("pmcid")),
        doi=_text(item.get("doi")),
        title=_text(item.get("title")),
        authors=_text(item.get("authorString")),
        journal=_text(journal.get("title")) or _text(item.get("journalTitle")),
        publisher=_text(item.get("publisher")) or _text(journal.get("publisher")),
        publication_date=date,
        date_precision=_precision(date),
        language=_text(item.get("language")),
        publication_types=kinds,
        abstract=_text(item.get("abstractText")),
        open_access=_flag(item.get("isOpenAccess")),
        in_epmc=_flag(item.get("inEPMC")),
        license=_text(item.get("license")),
        retraction_status="not_marked" if kinds else "unknown",
        landing_url=landing,
        missing_identifier=not (source and identifier),
    )


def articles(data: dict[str, Any], count: SearchCount, size: int) -> list[Article]:
    records = _object(data.get("resultList")).get("result")
    if not isinstance(records, list) or len(records) > min(size, count.hit_count):
        raise bad_response()
    if any(not isinstance(r, dict) or not r for r in records):
        raise bad_response()
    return [_article(r, count) for r in records]
