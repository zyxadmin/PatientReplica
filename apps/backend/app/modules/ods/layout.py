"""Workbook coordinates shared by import validation and read projections."""

import re

from app.modules.ods.schema import DictionaryEntry

type Values = list[str | None]
LABELS = (
    "序号",
    "数据域",
    "类别",
    "字段名称",
    "优先级",
    "数据类型",
    "单位",
    "所属工作表",
    "列序号",
    "备注/取数口径",
)
REQUIRED = {"数据域", "类别", "字段名称", "所属工作表", "列序号"}


def headings(header: Values) -> list[str]:
    return [(v or "").strip().replace(" ", "").replace("／", "/") for v in header]


def definition(header: Values, number: int, values: Values) -> DictionaryEntry:
    fields = dict(zip(headings(header), values, strict=False))
    column = (fields.get("列序号") or "").strip()
    position = int(column) if re.fullmatch(r"[0-9]{1,5}", column) else 0
    return DictionaryEntry(
        row_no=number,
        sequence=fields.get("序号"),
        data_domain=fields.get("数据域"),
        sheet_name=fields.get("所属工作表"),
        category=fields.get("类别"),
        field_name=fields.get("字段名称"),
        column_no=position if 1 <= position <= 16384 else None,
        priority=fields.get("优先级"),
        data_type=fields.get("数据类型"),
        unit=fields.get("单位"),
        remark=fields.get("备注/取数口径"),
    )


def letters(index: int) -> str:
    result = ""
    while index:
        index, offset = divmod(index - 1, 26)
        result = chr(65 + offset) + result
    return result


def coordinate(value: str) -> tuple[int, int]:
    found = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", value)
    if not found:
        raise ValueError("Invalid coordinate")
    col = 0
    for char in found[1]:
        col = col * 26 + ord(char) - 64
    row = int(found[2])
    if row > 1048576 or col > 16384:
        raise ValueError("Invalid coordinate")
    return col, row


def categories(header: Values, merges: list[str]) -> Values:
    groups = header.copy()
    for area in merges:
        start, end = area.split(":")
        left, top = coordinate(start)
        right, bottom = coordinate(end)
        if top != 1 or bottom != 1 or not left < right <= len(groups):
            raise ValueError("Invalid header merge")
        groups[left:right] = [groups[left - 1]] * (right - left)
    return groups
