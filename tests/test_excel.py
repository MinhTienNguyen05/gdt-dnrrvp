import json
import zipfile
from xml.etree import ElementTree as ET

import pytest

from dnrrvp.excel import MAIN, export_workbook


def test_workbook_preserves_identifiers_nulls_and_literal_formula_text(tmp_path):
    source = tmp_path / "records.jsonl"
    target = tmp_path / "output.xlsx"
    payload = {
        "dtnt_tin": "0012345678",
        "dtnt_ten": "=A1 & Công ty",
        "ghi_chu": None,
        "search": False,
    }
    source.write_text(json.dumps({"payload": payload}), encoding="utf-8")
    assert export_workbook(source, target) == 1
    with zipfile.ZipFile(target) as archive:
        root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        ns = {"m": MAIN}
        cells = {c.attrib["r"]: c for c in root.findall(".//m:c", ns)}
        assert cells["E2"].find("m:is/m:t", ns).text == "0012345678"
        assert cells["D2"].find("m:is/m:t", ns).text == "=A1 & Công ty"
        assert cells["D2"].find("m:f", ns) is None
        assert len(cells["G2"]) == 0
        assert cells["L2"].attrib["t"] == "b"
        assert cells["L2"].find("m:v", ns).text == "0"
    previous = target.read_bytes()
    source.write_text("invalid JSON", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        export_workbook(source, target)
    assert target.read_bytes() == previous
