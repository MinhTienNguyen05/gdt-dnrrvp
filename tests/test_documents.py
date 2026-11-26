import asyncio
import io
import json
import zipfile
from xml.etree import ElementTree as ET

import pytest

from dnrrvp.portal import PortalJobs
from dnrrvp.portal.documents import DocumentStore, candidates, multipart, single_result, xlsx_bytes
from dnrrvp.storage import Store


def test_candidates_use_issuer_not_printer_and_retain_range_provenance(tmp_path):
    s = Store(tmp_path / "db")
    PortalJobs(s, tmp_path)
    with s.db:
        s.db.execute(
            "INSERT INTO portal_nested(url,parent_url,root,method) VALUES('gettbphdtl.html?id=n','viewtbph.html?id=n&dtnt_tin=0101234567','dtls','GET')"
        )
        payload = {
            "dtls": [
                {
                    "ach_ma": "01GTKT3/001",
                    "kyhieu": "AB/11P",
                    "tu_so": 1,
                    "den_so": 100,
                    "nin_tin": "9999999999",
                }
            ]
        }
        s.db.execute(
            "INSERT INTO portal_nested_pages VALUES('gettbphdtl.html?id=n',1,'raw','sha',?,1)",
            (json.dumps(payload),),
        )
    rows = candidates(s.db, 1)
    assert rows[0]["query"]["tin"] == "0101234567"
    assert rows[0]["provenance"]["used_document_verified"] is False
    assert rows[0]["query"]["so"] == "1"
    docs = DocumentStore(s.db, tmp_path)
    assert docs.plan(1) == 3
    docs.export("test")
    assert (
        json.loads((tmp_path / "document_coverage.json").read_text())["complete_website_data"]
        is False
    )
    s.db.close()


def test_xlsx_and_multipart_preserve_tax_id_and_upload_bytes():
    rows = [{"tin": "0101234567", "mau": "01GTKT3/001", "kyhieu": "AB/11P", "so": "0000001"}]
    data = xlsx_bytes(rows, invoice=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        cells = sheet.findall(".//s:row", ns)[1].findall("s:c", ns)
        assert cells[0].find("s:is/s:t", ns).text == "0101234567"
        assert cells[3].find("s:v", ns).text == "1"
        assert len(cells) == 6
    body, ctype = multipart({"token": "test"}, "inputs.xlsx", data)
    assert data in body and b'name="fileUpload"' in body
    assert ctype.startswith("multipart/form-data; boundary=")


def test_single_document_requires_result_container_and_checks_echo():
    query = {"tin": "0101234567", "mau": "01GTKT3/001", "kyhieu": "AB/11P", "so": "1"}
    form = "".join(f'<input name="{k}" value="{v}">' for k, v in query.items())
    body = (
        form
        + '<div id="ketqua"><table><tr><td>Mẫu số</td><td>01GTKT3/001</td></tr><tr><td>Trạng thái hóa đơn</td><td>Có giá trị sử dụng</td></tr></table></div>'
    ).encode()
    result = single_result(body, query)
    assert result["has_values"]
    assert result["fields"][1]["value"] == "Có giá trị sử dụng"
    with pytest.raises(ValueError, match="document_query_echo_mismatch"):
        single_result(body, {**query, "tin": "9999999999"})
    with pytest.raises(ValueError, match="document_result_container_missing"):
        single_result(b"<html>login</html>", query)
    empty = single_result(
        '<div id="ketqua"><table><tr><td>Mẫu số</td><td></td></tr></table></div>'.encode(), {}
    )
    assert not empty["has_values"]


def test_legacy_excel_preserves_identifier_and_numeric_document_number():
    import xlrd

    from dnrrvp.portal.documents import xls_bytes

    data = xls_bytes(
        [{"tin": "0101234567", "mau": "01GTKT3/001", "kyhieu": "AB/11P", "so": "0000001"}],
        invoice=True,
    )
    sheet = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
    assert sheet.row_values(1) == ["0101234567", "01GTKT3/001", "AB/11P", 1, 0, 0]


def test_batch_upload_json_is_not_parsed_as_html():
    from scrapy.http import TextResponse

    from dnrrvp.spiders.documents import DocumentLookupSpider

    spider = object.__new__(DocumentLookupSpider)
    spider.archive = lambda response, label: None
    spider.batch_request = lambda: "next-request"
    response = TextResponse(
        "https://example.test/upload", body=b'{"message":null,"dtlList":null}', encoding="utf-8"
    )

    async def collect():
        return [result async for result in spider.upload_done(response)]

    assert asyncio.run(collect()) == ["next-request"]
    assert spider.stage == "batch_read"
