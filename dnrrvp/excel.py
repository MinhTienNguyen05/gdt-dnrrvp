"""Business workbook matching the published DNRRVP column layout."""

import json
import os
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

COLUMNS = (
    ("cqt_id", "Mã cơ quan thuế (Tax authority ID)"),
    ("doi_tuong", "Đối tượng (Subject)"),
    ("dtnt_dchi", "Địa chỉ đối tượng nộp thuế (Taxpayer address)"),
    ("dtnt_ten", "Tên đối tượng nộp thuế (Taxpayer name)"),
    ("dtnt_tin", "Mã số thuế (Tax ID)"),
    ("dtnt_tin_ten", "Mã số thuế và tên (Tax ID and name)"),
    ("ghi_chu", "Ghi chú (Note)"),
    ("ma_cqt", "Mã cơ quan thuế (Tax authority code)"),
    ("ngay_dung_su_dung", "Ngày dừng sử dụng (Use termination date)"),
    ("ngay_quyetdinh", "Ngày quyết định (Decision date)"),
    ("ngay_thong_bao", "Ngày thông báo (Notice date)"),
    ("search", "Thông tin tìm kiếm (Search information)"),
    ("so_qdinh", "Số quyết định (Decision number)"),
    ("ten_cqt", "Tên cơ quan thuế (Tax authority name)"),
    ("thu_truong", "Thủ trưởng (Head of authority)"),
    ("tthai_bcao", "Trạng thái báo cáo (Report status)"),
)
SHEET_NAME = "rename"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def cell(reference, value):
    if value is None:
        return f'<c r="{reference}"/>'
    if isinstance(value, bool):
        return f'<c r="{reference}" t="b"><v>{int(value)}</v></c>'
    # Source codes, dates and formula-like values remain literal text.
    text = escape(str(value))
    return f'<c r="{reference}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def export_workbook(source, target):
    """Stream all JSONL rows, preserving duplicates and nulls; publish atomically."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(suffix=".xlsx", dir=target.parent)
    os.close(fd)
    count = 0
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "[Content_Types].xml",
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                "</Types>",
            )
            archive.writestr(
                "_rels/.rels",
                f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" '
                f'Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
            )
            archive.writestr(
                "xl/workbook.xml",
                f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>'
                f'<sheet name="{SHEET_NAME}" sheetId="1" r:id="rId1"/></sheets></workbook>',
            )
            archive.writestr(
                "xl/_rels/workbook.xml.rels",
                f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" '
                f'Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
            )
            with archive.open("xl/worksheets/sheet1.xml", "w") as stream:

                def write(text):
                    stream.write(text.encode("utf-8"))

                write(
                    f'<worksheet xmlns="{MAIN}"><sheetViews><sheetView workbookViewId="0">'
                    '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                    "</sheetView></sheetViews><sheetData>"
                )
                write(
                    '<row r="1">'
                    + "".join(
                        cell(f"{chr(65 + i)}1", label) for i, (_, label) in enumerate(COLUMNS)
                    )
                    + "</row>"
                )
                with Path(source).open(encoding="utf-8") as records:
                    for count, line in enumerate(records, 1):
                        if count > 1_048_575:
                            raise ValueError("Workbook exceeds Excel row limit")
                        payload = json.loads(line)["payload"]
                        number = count + 1
                        write(
                            f'<row r="{number}">'
                            + "".join(
                                cell(f"{chr(65 + i)}{number}", payload.get(key))
                                for i, (key, _) in enumerate(COLUMNS)
                            )
                            + "</row>"
                        )
                write(f'</sheetData><autoFilter ref="A1:P{count + 1}"/></worksheet>')
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return count
