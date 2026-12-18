"""Tiny synthetic containers for intake. No installed Excel editor or patient data."""

from io import BytesIO
from struct import pack, pack_into
from zipfile import ZipFile


def xlsx(value="private-marker"):
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006"
    media = "application/vnd.openxmlformats-officedocument"
    buf = BytesIO()
    with ZipFile(buf, "w") as book:
        book.writestr(
            "[Content_Types].xml",
            f"""<Types xmlns="{package}/content-types">
          <Default Extension="rels" ContentType="{media}.package.relationships+xml"/>
          <Default Extension="xml" ContentType="application/xml"/>
          <Override PartName="/xl/workbook.xml"
            ContentType="{media}.spreadsheetml.sheet.main+xml"/>
          <Override PartName="/xl/worksheets/sheet1.xml"
            ContentType="{media}.spreadsheetml.worksheet+xml"/></Types>""",
        )
        for path, kind, target in [
            ("_rels/.rels", "officeDocument", "xl/workbook.xml"),
            ("xl/_rels/workbook.xml.rels", "worksheet", "worksheets/sheet1.xml"),
        ]:
            book.writestr(
                path,
                f"""<Relationships xmlns="{package}/relationships">
              <Relationship Id="rId1" Type="{rel}/{kind}" Target="{target}"/></Relationships>""",
            )
        book.writestr(
            "xl/workbook.xml",
            f"""<workbook xmlns="{main}" xmlns:r="{rel}">
          <sheets><sheet name="示例" sheetId="1" r:id="rId1"/></sheets></workbook>""",
        )
        book.writestr(
            "xl/worksheets/sheet1.xml",
            f"""<worksheet xmlns="{main}"><sheetData>
          <row r="1"><c r="A1" t="inlineStr"><is><t>标识</t></is></c></row>
          <row r="2"><c r="A2" t="inlineStr"><is><t>脱敏患者编号</t></is></c></row>
          <row r="3"><c r="A3" t="inlineStr"><is><t>{value}</t></is></c></row>
          </sheetData></worksheet>""",
        )
    return buf.getvalue()


def xls():
    """Compound file with a 4096-byte Workbook stream and one empty BIFF8 sheet."""
    free, end, fat = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
    header = bytearray(512)
    header[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    pack_into("<5H", header, 24, 62, 3, 0xFFFE, 9, 6)
    pack_into("<9I", header, 40, 0, 1, 1, 0, 4096, end, 0, end, 0)
    pack_into("<109I", header, 76, 0, *([free] * 108))
    allocation = pack("<128I", fat, end, *range(3, 10), end, *([free] * 118))
    directory = bytearray(512)
    for offset, name, kind, child, start, size in (
        (0, "Root Entry", 5, 1, end, 0),
        (128, "Workbook", 2, free, 2, 4096),
    ):
        encoded = (name + "\0").encode("utf-16le")
        directory[offset : offset + len(encoded)] = encoded
        pack_into("<HBBIII", directory, offset + 64, len(encoded), kind, 1, free, free, child)
        pack_into("<IQ", directory, offset + 116, start, size)

    def bof(kind):
        return pack("<6HII", 0x0809, 16, 0x0600, kind, 0x0DBB, 1997, 0x41, 6)

    eof = pack("<HH", 10, 0)
    boundsheet = pack("<HHIBBBB", 0x85, 9, 37, 0, 0, 1, 0) + b"A"
    stream = bof(5) + boundsheet + eof + bof(16) + eof
    return bytes(header + allocation + directory + stream.ljust(4096, b"\0"))
