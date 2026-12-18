"""Synthetic OOXML for independent import checks."""

from datetime import date
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.utils.datetime import MAC_EPOCH

DOMAIN = "完整数据域/短表与跨期观察"
DICT = [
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
]
GROUPS = ["基础", None, "观察", None, "时间", "报告", "公式", None, "外部", "时间"]
FIELDS = [
    "脱敏患者编号",
    "就诊流水号",
    "评分",
    "评分",
    "记录时间",
    "原文",
    "有缓存",
    "无缓存",
    "长编号",
    "采样时间",
]
REPORT = "  private-marker\n" + "虚构文本，🙂\n" * 1600 + "  "
LONG = "1234567890123456789"


def definitions(fields=FIELDS):
    category = None
    for i, name in enumerate(fields, 1):
        category = GROUPS[i - 1] or category
        yield [f"D{i}", DOMAIN, category, name, "高", "文本", None, "短表", str(i), "仅供测试"]


def workbook(*, mac=False, defect=None, empty=False, extra=0):
    book = Workbook()
    if mac:
        book.epoch = MAC_EPOCH
    sheet = book.active
    sheet.title = "短表"
    sheet.append(GROUPS)
    for region in ("A1:B1", "C1:D1", "G1:H1"):
        sheet.merge_cells(region)
    fields = FIELDS.copy()
    if defect == "identifier":
        fields[0] = "其他"
    sheet.append(fields)
    if not empty:
        sheet.append(
            [
                "001234",
                7,
                3.2,
                None,
                date(2025, 3, 10),
                REPORT,
                "=1+2",
                "=4+5",
                123456789,
                "2025-02-01",
            ]
        )
        sheet["B3"].number_format = "000000"
        sheet["C3"].number_format = "0.00"
        sheet["E3"].number_format = "yyyy-mm-dd"
        sheet.append([])
        sheet.append(["001234", "000007", "", "  "])
        sheet.append(["001234", "000007", "3", "4"])
        sheet.append([None, "000008", "5", "6"])
        for n in range(extra):
            sheet.append(["001234", "000009", str(n)])
        if defect == "merge":
            sheet.merge_cells("C5:D5")
    if defect != "dictionary":
        dictionary = book.create_sheet("字段字典")
        dictionary.append(DICT[::-1] if mac else DICT)
        # Reverse order ensures that matching by row or field name is incorrect.
        for row in reversed(list(definitions(fields))):
            dictionary.append(row[::-1] if mac else row)
        if defect == "category":
            dictionary["C2"] = "错误类别"
        if defect == "mapping":
            dictionary["D2"] = "不匹配"
        if defect == "duplicate":
            dictionary["I2"] = "9"
        if defect == "partial":
            other = book.create_sheet("另一域")
            other.append(["基础", "检查"])
            other.append(["脱敏患者编号", "报告"])
            other.append(["001234", "private-marker"])
            other.merge_cells("A3:B3")
            for n, (cat, field) in enumerate([("基础", "脱敏患者编号"), ("检查", "报告")], 1):
                dictionary.append(
                    [f"X{n}", "其他完整域", cat, field, "高", "文本", None, "另一域", str(n), None]
                )
    buf = BytesIO()
    book.save(buf)
    if empty:
        return buf.getvalue()
    out = BytesIO()
    with ZipFile(buf) as src, ZipFile(out, "w", ZIP_DEFLATED) as target:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(data)
                cells = {node.attrib["r"]: node for node in root.findall(".//{*}c")}
                cells["G3"].find("{*}v").text = "999"
                cells["I3"].find("{*}v").text = LONG
                ns = root.tag.split("}")[0] + "}"
                ET.SubElement(ET.SubElement(cells["C5"], ns + "is"), ns + "t").text = ""
                data = ET.tostring(root, encoding="utf-8")
            target.writestr(name, data)
    return out.getvalue()
