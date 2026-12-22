"""Incremental OOXML reader. Never extract archive paths or follow external links."""

import posixpath
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import cast
from xml.etree.ElementTree import Element, XMLPullParser
from zipfile import ZipFile

from openpyxl.styles.numbers import BUILTIN_FORMATS  # type: ignore[import-untyped]

from app.modules.ods import cells, layout


class ResourceLimit(Exception):
    pass


@dataclass
class Row:
    number: int
    values: layout.Values
    meta: dict[str, object]


@dataclass
class Tab:
    name: str
    part: str
    headers: list[layout.Values] = field(default_factory=list)
    merges: list[str] = field(default_factory=list)
    domain: str | None = None
    fault: tuple[int, int] | None = None
    patient: int = 0

    @property
    def dictionary(self) -> bool:
        return self.name == "字段字典"


def elements(book: ZipFile, path: str, tags: set[str]) -> Iterator[Element]:
    parser = XMLPullParser(events=("start", "end"))
    stack: list[Element] = []
    retained = 0
    matches: dict[str, bool] = {}
    tail = b""
    with book.open(path) as stream:
        while data := stream.read(65536):
            if b"\0" in data or b"<!DOCTYPE" in tail + data:
                raise ValueError("Unsupported XML")
            tail = data[-10:]
            parser.feed(data)
            for event, node in cast(Iterator[tuple[str, Element]], parser.read_events()):
                if node.tag not in matches:
                    matches[node.tag] = node.tag.rsplit("}", 1)[-1] in tags
                selected = matches[node.tag]
                if event == "start":
                    stack.append(node)
                    retained += selected
                    continue
                stack.pop()
                if selected:
                    retained -= 1
                    yield node
                if selected or not retained:
                    if stack:
                        stack[-1].remove(node)
                    node.clear()
    parser.close()


def target(base: str, value: str) -> str:
    path = posixpath.normpath(posixpath.join(base, value)).lstrip("/")
    if path.startswith("../") or ":" in path or "\\" in path:
        raise ValueError("Invalid part")
    return path


class Workbook:
    def __init__(
        self, book: ZipFile, expanded: int, shared: int, progress: Callable[[], None] | None = None
    ):
        self.progress = progress
        self.book = book
        entries = book.infolist()
        if sum(i.file_size for i in entries) > expanded:
            raise ResourceLimit
        if len(entries) != len(set(book.namelist())):
            raise ValueError("Ambiguous archive")
        root = next(
            target("", r.attrib["Target"])
            for r in elements(book, "_rels/.rels", {"Relationship"})
            if r.attrib["Type"].endswith("/officeDocument") and r.get("TargetMode") != "External"
        )
        base, name = posixpath.split(root)
        rels = posixpath.join(base, "_rels", name + ".rels")
        parts: dict[str, str] = {}
        self.strings: list[str] = []
        self.formats = ["General"]
        self.mac = False
        for r in elements(book, rels, {"Relationship"}):
            if r.get("TargetMode") == "External":
                continue
            part = target(base, r.attrib["Target"])
            kind = r.attrib["Type"].split("/")[-1]
            if kind == "worksheet":
                parts[r.attrib["Id"]] = part
            elif kind == "sharedStrings":
                if book.getinfo(part).file_size > shared:
                    raise ResourceLimit
                for si in elements(book, part, {"si"}):
                    if self.progress:
                        self.progress()
                    self.strings.append(cells.rich(si))
            elif kind == "styles":
                formats = dict(BUILTIN_FORMATS)
                for item in elements(book, part, {"numFmt", "cellXfs"}):
                    if item.tag.endswith("numFmt"):
                        formats[int(item.attrib["numFmtId"])] = item.attrib["formatCode"]
                    else:
                        self.formats = [
                            formats.get(int(x.get("numFmtId", "0")), "unknown")
                            for x in item.findall("{*}xf")
                        ] or ["General"]
        self.tabs: list[Tab] = []
        for item in elements(book, root, {"workbookPr", "sheet"}):
            if item.tag.endswith("workbookPr"):
                self.mac = item.get("date1904") in ("true", "1")
            else:
                ref = next(v for k, v in item.attrib.items() if k.endswith("}id"))
                title = item.attrib["name"]
                if not title or len(title) > 128 or any(t.name == title for t in self.tabs):
                    raise ValueError("Invalid sheet")
                self.tabs.append(Tab(title, parts[ref]))

    def rows(
        self, tab: Tab, scan: bool = False, *, targets: set[int] | None = None
    ) -> Iterator[Row]:
        shared: dict[str, tuple[str, str]] = {}
        columns: list[str] = []
        last = 0
        width = 0 if scan else len(tab.headers[-1])
        for node in elements(self.book, tab.part, {"row", "mergeCell"}):
            if self.progress:
                self.progress()
            if node.tag.endswith("mergeCell"):
                if scan:
                    area = node.attrib["ref"]
                    start, _, end = area.partition(":")
                    col, row = layout.coordinate(start)
                    right, bottom = layout.coordinate(end or start)
                    if tab.dictionary or row != 1 or bottom != 1 or right <= col:
                        tab.fault = (row, col)
                    else:
                        tab.merges.append(area)
                continue
            number = int(node.get("r", str(last + 1)))
            if not last < number <= 1048576:
                raise ValueError("Invalid row")
            last = number
            if targets is not None and number not in targets:
                # Prior inspection validated the identical original. Only a shared formula
                # master can affect a later target. Keep its normal decoding and address.
                if not any(
                    child.get("t") == "shared"
                    and child.text
                    and child.tag.rsplit("}", 1)[-1] == "f"
                    for cell in node
                    for child in cell
                ):
                    continue
            if scan and number > (1 if tab.dictionary else 2):
                # Reject unnamed nonempty columns before persisting any records for this sheet.
                header_width = len(tab.headers[-1])
                if not columns:
                    columns = [layout.letters(i) for i in range(1, header_width + 1)]
                offset = 0
                for source in node:
                    if source.tag.rsplit("}", 1)[-1] != "c":
                        continue
                    offset += 1
                    ref = source.get("r")
                    # Dense sequential references are already known to be inside the header.
                    if offset <= header_width and (
                        not ref or ref == f"{columns[offset - 1]}{number}"
                    ):
                        continue
                    position = layout.coordinate(ref)[0] if ref else offset
                    if position > header_width and any(
                        source.find("{*}" + k) is not None for k in ("f", "is", "v")
                    ):
                        tab.fault = (number, position)
                        break
                continue
            values: layout.Values = []
            meta: dict[str, object] = {}
            for cell in node.findall("{*}c"):
                address = cell.get("r")
                index, r = layout.coordinate(address) if address else (len(values) + 1, number)
                if r != number or index <= len(values) or index > 16384:
                    raise ValueError("Invalid column")
                value, info = cells.decode(
                    cell,
                    self.strings,
                    self.formats,
                    self.mac,
                    shared,
                    address or f"{layout.letters(index)}{number}",
                )
                values.extend([None] * (index - len(values) - 1))
                values.append(value)
                if info:
                    meta[str(index)] = info
            while values and values[-1] is None:
                values.pop()
            if not values:
                continue
            if width and any(v is not None for v in values[width:]):
                raise ValueError("Data beyond header")
            if width:
                values = values[:width] + [None] * max(0, width - len(values))
            if targets is None or number in targets:
                yield Row(number, values, meta)

    def inspect(self) -> bool:
        for tab in self.tabs:
            size = 1 if tab.dictionary else 2
            tab.headers = [[] for _ in range(size)]
            for row in self.rows(tab, scan=True):
                tab.headers[row.number - 1] = row.values
            width = max(map(len, tab.headers))
            for header in tab.headers:
                header.extend([None] * (width - len(header)))
            if not width or not all(tab.headers[-1]):
                tab.fault = (size, 1)
        lookup = {t.name: t for t in self.tabs if not t.dictionary}
        dictionary = next((t for t in self.tabs if t.dictionary), None)
        if not dictionary or dictionary.fault or not lookup:
            return False
        labels = layout.headings(dictionary.headers[0])
        if not layout.REQUIRED.issubset(labels) or len(labels) != len(set(labels)):
            return False
        seen: set[tuple[str, int]] = set()
        groups: dict[str, layout.Values] = {}
        for tab in lookup.values():
            try:
                groups[tab.name] = layout.categories(tab.headers[0], tab.merges)
            except ValueError:
                tab.fault = (1, 1)
            fields = tab.headers[1]
            if fields.count("脱敏患者编号") != 1:
                tab.fault = (2, 1)
            else:
                tab.patient = fields.index("脱敏患者编号") + 1
        for row in self.rows(dictionary):
            if row.number == 1:
                continue
            d = layout.definition(dictionary.headers[0], row.number, row.values)
            if not d.sheet_name or d.sheet_name not in lookup:
                return False
            tab = lookup[d.sheet_name]
            if tab.fault:
                continue
            col = d.column_no
            if not col or col > len(tab.headers[1]) or (tab.name, col) in seen:
                tab.fault = (2, col or 1)
                continue
            seen.add((tab.name, col))
            if (
                not d.data_domain
                or len(d.data_domain) > 255
                or tab.domain not in (None, d.data_domain)
            ):
                tab.fault = (1, col)
            elif d.field_name != tab.headers[1][col - 1]:
                tab.fault = (2, col)
            elif not d.category or d.category != groups[tab.name][col - 1]:
                tab.fault = (1, col)
            else:
                tab.domain = d.data_domain
        for tab in lookup.values():
            for col in range(1, len(tab.headers[1]) + 1):
                if not tab.fault and (tab.name, col) not in seen:
                    tab.fault = (2, col)
        return True
