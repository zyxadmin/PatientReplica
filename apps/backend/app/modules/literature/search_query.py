"""Strict decoding for the two private headers and the Europe PMC query compiler."""

import base64
import json
import re
from collections.abc import Sequence

from pydantic import ValidationError
from starlette.datastructures import Headers, QueryParams

from app.core.exceptions import ApplicationError
from app.modules.literature.search_schema import Conditions, Phrases


def invalid() -> ApplicationError:
    return ApplicationError(
        422, "SEARCH_INVALID", "请检查筛选项及公开医学短语，不能包含个人信息或查询语法"
    )


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise invalid()
    return result


def _term_error(exc: ValidationError) -> ApplicationError:
    # Only controlled labels and messages may cross the HTTP boundary.
    error = exc.errors(include_input=False, include_context=False, include_url=False)[0]
    location = error["loc"]
    labels = {"temporary_terms": "临时词", "extra_terms": "附加词"}
    label = labels.get(str(location[0])) if location else None
    if not label:
        return ApplicationError(422, "SEARCH_INVALID", "检索词头只接受临时词和附加词数组")
    reason = {
        "too_long": "每组限 1 至 5 条",
        "too_short": "每组限 1 至 5 条",
        "list_type": "请使用短语数组，每组限 1 至 5 条",
        "string_too_long": "每条最多 80 个字符",
        "string_too_short": "短语不能为空",
        "string_type": "每条须为文本",
    }.get(error["type"], "仅接受公开医学短语，请移除个人信息、病历内容、控制字符或查询语法")
    return ApplicationError(422, "SEARCH_INVALID", f"{label}校验失败，{reason}")


def _decode(text: str) -> Phrases:
    if len(text) > 3072 or not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise invalid()
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        if base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != text:
            raise invalid()
        phrases = Phrases.model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs))
        if not phrases.model_fields_set:
            raise invalid()
        return phrases
    except ValidationError as exc:
        raise _term_error(exc) from None
    except (ValueError, RecursionError):
        raise invalid() from None


def inputs(headers: Headers, params: QueryParams, *, page: bool) -> tuple[Phrases, str | None]:
    for name in params:
        values = params.getlist(name)
        if name in {"languages", "publication_types", "sources", "licenses"}:
            if len(values) != len(set(values)):
                raise invalid()
        elif len(values) != 1:
            raise invalid()
        elif name in {"open_access", "in_epmc"}:
            if values[0] not in {"true", "false"}:
                raise invalid()
        elif not re.fullmatch(r"[0-9]+", values[0]):
            raise invalid()
        elif name in {"year_from", "year_to"} and len(values[0]) != 4:
            raise invalid()
    words = headers.getlist("x-literature-terms")
    cursors = headers.getlist("x-literature-cursor")
    if len(words) > 1 or len(cursors) > int(page):
        raise invalid()
    if cursors and (not cursors[0] or len(cursors[0]) > 4096 or "," in cursors[0]):
        raise invalid()
    return _decode(words[0]) if words else Phrases(), cursors[0] if cursors else None


def _phrases(terms: Sequence[str]) -> str:
    unique: dict[str, str] = {}
    for term in terms:
        unique.setdefault(term.casefold(), term)
    return "(" + " OR ".join(f'TITLE_ABS:"{term}"' for term in unique.values()) + ")"


def compile_query(filters: Conditions, keywords: list[str], extra: list[str]) -> str:
    clauses = [_phrases(keywords)]
    if extra:
        clauses.append(_phrases(extra))
    if filters.year_from is not None:
        clauses.append(f"PUB_YEAR:[{filters.year_from} TO {filters.year_to}]")
    if filters.languages:
        clauses.append("LANG:eng")
    if filters.publication_types:
        types = [f'PUB_TYPE:"{value}"' for value in filters.publication_types]
        clauses.append(types[0] if len(types) == 1 else "(" + " OR ".join(types) + ")")
    if filters.sources:
        clauses.append("SRC:MED")
    if filters.open_access:
        clauses.append("OPEN_ACCESS:Y")
    if filters.in_epmc:
        clauses.append("IN_EPMC:Y")
    return "(" + " AND ".join(clauses) + ') NOT PUB_TYPE:"Retracted Publication"'
