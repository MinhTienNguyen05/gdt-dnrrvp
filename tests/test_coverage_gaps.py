import json
import sqlite3

from dnrrvp.portal.documents import DocumentStore, batch_input_echo
from dnrrvp.portal.parsing import declared_unpaginated_limit

PAGE = """
options_grid_a.url = "/gettbphdtl.html?id=1&amp;ltd=0";
options_grid_a.rowNum = 1000;
options_grid_a.loadonce = true;
options_grid_b.url = "/getother.html?id=1";
options_grid_b.rowNum = 20;
"""


def test_loadonce_limit_requires_matching_url_rownum_and_loadonce():
    assert declared_unpaginated_limit(PAGE, "gettbphdtl.html?id=1&ltd=0") == 1000
    assert declared_unpaginated_limit(PAGE, "getother.html?id=1") is None  # no loadonce
    assert declared_unpaginated_limit(PAGE, "gettbphdtl.html?id=2&ltd=0") is None
    assert declared_unpaginated_limit("", "x.html") is None


QUERY = {
    "status": "1",
    "rows": [{"tin": "0100773194", "mau": "01gtkt3/001", "kyhieu": "AD/11P", "so": "1"}],
}


def echo(**over):
    row = {
        "tin": "0100773194",
        "mauHoaDon": "01gtkt3/001",
        "kyHieu": "AD/11P",
        "soHoaDon": "1",
        "tthai": "1",
    }
    row.update(over)
    return [{"list": [], "paramSearch": {"dktc": [{"tin": "MST", "tthai": "1"}, row]}}]


def test_batch_echo_confirms_only_when_every_input_and_status_match():
    assert batch_input_echo(echo(), QUERY)
    assert not batch_input_echo(echo(soHoaDon="2"), QUERY)
    assert not batch_input_echo(echo(tthai="2"), QUERY)
    assert not batch_input_echo([{"list": [], "paramSearch": None}], QUERY)
    assert not batch_input_echo(None, QUERY)


def test_reclassify_batch_empty_promotes_only_echoed_results(tmp_path):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    store = DocumentStore(db, output=tmp_path)
    for ident, pages in (("ok", echo()), ("bad", echo(soHoaDon="9"))):
        db.execute(
            "INSERT INTO document_queries(id,kind,query,status,result) VALUES(?,?,?,?,?)",
            (
                ident,
                "invoice_batch",
                json.dumps(QUERY),
                "unconfirmed_empty",
                json.dumps({"pages": pages}),
            ),
        )
    assert store.reclassify_batch_empty() == 1
    status = dict(db.execute("SELECT id,status FROM document_queries"))
    assert status == {"ok": "empty_result", "bad": "unconfirmed_empty"}
    assert json.loads(
        db.execute("SELECT result FROM document_queries WHERE id='ok'").fetchone()[0]
    )["input_echo_confirmed"]
