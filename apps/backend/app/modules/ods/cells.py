"""Decode one OOXML cell without evaluating Excel expressions."""

import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import Element

from openpyxl.formula.translate import Translator  # type: ignore[import-untyped]
from openpyxl.styles.numbers import is_date_format, is_datetime, is_timedelta_format  # type: ignore[import-untyped]
from openpyxl.utils.datetime import MAC_EPOCH, WINDOWS_EPOCH, from_excel  # type: ignore[import-untyped]

type Meta = dict[str, str | None]


def rich(node: Element) -> str:
    return "".join(t.text or "" for t in node.findall("{*}t") + node.findall("{*}r/{*}t"))


def display_date(date: datetime, fmt: str) -> str:
    pattern = fmt.lower()
    if "h" not in pattern and "s" not in pattern:
        return date.date().isoformat()
    if "s" not in pattern:
        date += timedelta(seconds=30)
    return date.isoformat(" ", timespec="seconds" if "s" in pattern else "minutes")


def clock_value(days: Decimal, fmt: str) -> str:
    pattern = fmt.lower().split(";")[0]
    if not re.fullmatch(r"(?:\[h{1,2}\]|h{1,2}):mm(?::ss)?", pattern) or days < 0:
        raise ValueError
    seconds = "s" in pattern
    total = int((days * (86400 if seconds else 1440)).to_integral_value())
    minutes, second = divmod(total, 60) if seconds else (total, 0)
    hour, minute = divmod(minutes, 60)
    if not pattern.startswith("["):
        hour %= 24
    return f"{hour:02}:{minute:02}" + (f":{second:02}" if seconds else "")


def numeric(value: str, fmt: str, mac: bool, info: Meta) -> str:
    if fmt == "General" and len(value.lstrip("+-")) <= 15:
        return value
    info.update(source=value, format=fmt)
    try:
        number = Decimal(value)
        if not number.is_finite() or abs(number.adjusted()) > 308:
            raise ValueError
        if is_date_format(fmt):
            info["date_system"] = "1904" if mac else "1900"
            if is_timedelta_format(fmt) or is_datetime(fmt.lower()) == "time":
                return clock_value(number, fmt)
            if mac and 0 <= number < 1:
                return display_date(MAC_EPOCH + timedelta(days=float(number)), fmt)
            if number < 1 or (not mac and 60 <= number < 61):
                raise ValueError
            date = from_excel(float(number), epoch=MAC_EPOCH if mac else WINDOWS_EPOCH)
            if isinstance(date, datetime):
                return display_date(date, fmt)
            raise ValueError
        if len(number.as_tuple().digits) > 15:
            info["reason"] = "LONG_NUMBER"
            return value
        if re.fullmatch(r"0{1,255}(?:\.0{1,30})?", fmt):
            whole, _, fraction = fmt.partition(".")
            # Never round away a nonzero digit for display.
            rendered = f"{number:.{len(fraction)}f}"
            if Decimal(rendered) == number:
                return rendered.zfill(
                    len(whole) + len(fraction) + int(bool(fraction)) + int(number < 0)
                )
        if fmt not in {"General", "@"}:
            info["reason"] = "ORIGINAL_FORMAT"
    except (ValueError, InvalidOperation, OverflowError):
        info["reason"] = "UNREPRESENTED_NUMBER"
    return value


def decode(
    cell: Element,
    strings: list[str],
    formats: list[str],
    mac: bool,
    shared: dict[str, tuple[str, str]],
    address: str,
) -> tuple[str | None, Meta]:
    kind = cell.get("t", "n")
    src = cell.findtext("{*}v")
    formula = cell.find("{*}f")
    info: Meta = {}
    if formula is not None:
        expression = "=" + (formula.text or "")
        if formula.get("t") == "shared":
            key = formula.attrib["si"]
            info["shared_index"] = key
            if formula.text:
                shared[key] = (address, expression)
            else:
                origin, master = shared[key]
                info.update(shared_origin=origin, shared_master=master)
                expression = Translator(master, origin=origin).translate_formula(address)
        info.update(formula=expression, cache=src or None)
        if not src:
            info["reason"] = "FORMULA_NO_CACHE"
            return expression, info
    if kind == "inlineStr":
        inline = cell.find("{*}is")
        return (rich(inline) if inline is not None else None), info
    if src is None:
        return None, info
    if kind == "s":
        if not src.isdecimal():
            raise ValueError("Invalid shared string")
        return strings[int(src)], info
    if kind in ("n", "d") and src:
        style = int(cell.get("s", "0"))
        if style < 0:
            raise ValueError("Invalid style")
        fmt = formats[style]
        if kind == "d":
            info.update(source=src, format=fmt)
            if is_date_format(fmt):
                try:
                    # Preserve ISO offsets and subsecond values in metadata.
                    return display_date(datetime.fromisoformat(src).replace(tzinfo=None), fmt), info
                except (ValueError, OverflowError):
                    info["reason"] = "UNREPRESENTED_DATE"
            return src, info
        return numeric(src, fmt, mac, info), info
    if kind == "b":
        info.update(source=src, format="boolean")
        return ("TRUE" if src == "1" else "FALSE"), info
    if kind not in ("str", "d"):
        info.update(source=src, reason="SPECIAL_CELL", format=kind)
    return src, info
