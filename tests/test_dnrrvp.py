import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from scrapy.http import HtmlResponse

from dnrrvp.operations import audit, export
from dnrrvp.parsing import results
from dnrrvp.spiders.businesses import DnrrSpider
from dnrrvp.storage import Store
from tests.helpers import outputs


def payload(page=1, records=16):
    count = min(15, records - (page - 1) * 15) if records else 0
    return json.dumps(
        {
            "page": page,
            "total": (records + 14) // 15,
            "records": records,
            "list": [
                {
                    "dtnt_tin_ten": f"Company {i + (page - 1) * 15}",
                    "mst": "0012345678",
                    "so_qdinh": f"Q{i}",
                    "ngay_quyetdinh": "2024-01-01",
                }
                for i in range(count)
            ],
        }
    )


def seeded(tmp_path):
    store = Store(tmp_path / "data.db")
    store.catalog("", [{"ma": "10100", "ten": "Parent"}])
    store.catalog("10100", [{"ma": "10100", "ten": "Parent"}, {"ma": "10101", "ten": "Child"}])
    store.plan(15)
    return store


def save(store, task, tmp_path, page=1, records=16):
    path = tmp_path / f"{page}.json"
    path.write_text(payload(page, records))
    parsed = results(path.read_text(), page, 15)
    store.save(task, parsed, str(path), "session1")


@pytest.mark.parametrize("rows", [0, 10, 51, 70, 100])
def test_row_limits_prevent_unsafe_requests(tmp_path, rows):
    with pytest.raises(ValueError, match="15 and 50"):
        DnrrSpider(db=str(tmp_path / "test.db"), rows=rows)


def test_catalog_retains_parent_and_child_units(tmp_path):
    store = seeded(tmp_path)
    assert len(store.tasks()) == 2
    assert store.summary()["provinces"] == 1
    assert not store.summary()["complete"]


@pytest.mark.parametrize(
    "body",
    [
        "",
        "<html>invalid token</html>",
        '{"strMess":"Sai mã xác thực"}',
        '{"records":0}',
        '{"page":1,"total":0,"records":0,"list":null}',
    ],
)
def test_errors_cannot_become_successful_empty_results(body):
    with pytest.raises(ValueError):
        results(body, 1, 15)


def test_wrong_page_and_wrong_row_count_are_rejected():
    with pytest.raises(ValueError, match="pagination_mismatch"):
        results(payload(), 2, 15)
    value = json.loads(payload())
    value["list"].pop()
    with pytest.raises(ValueError, match="unexpected_row_count"):
        results(json.dumps(value), 1, 15)


def test_all_pages_commit_atomically_and_total_records_match(tmp_path):
    store = seeded(tmp_path)
    task = store.tasks()[0]
    save(store, task, tmp_path, 1)
    assert (
        store.db.execute("SELECT next_page FROM tasks WHERE id=?", (task["id"],)).fetchone()[0] == 2
    )
    assert store.summary()["records"] == 15
    save(store, task, tmp_path, 2)
    assert store.summary()["records"] == 16
    assert store.summary()["tasks"] == {"complete": 1, "pending": 1}
    assert audit(store)["passed"]


def test_source_changes_do_not_advance_checkpoint(tmp_path):
    store = seeded(tmp_path)
    task = store.tasks()[0]
    save(store, task, tmp_path)
    with pytest.raises(ValueError, match="source_changed"):
        save(store, task, tmp_path, 2, records=17)
    assert (
        store.db.execute("SELECT next_page FROM tasks WHERE id=?", (task["id"],)).fetchone()[0] == 2
    )
    assert store.summary()["records"] == 15


def test_archive_checksum_tampering_is_detected(tmp_path):
    store = seeded(tmp_path)
    task = store.tasks()[0]
    save(store, task, tmp_path)
    path = Path(store.db.execute("SELECT raw_path FROM pages").fetchone()[0])
    path.write_text(path.read_text() + " ")
    assert not audit(store)["passed"]


def test_export_retains_every_json_field_and_provenance(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = seeded(tmp_path)
    task = store.tasks()[0]
    save(store, task, tmp_path)
    manifest = export(store)
    assert manifest["records"] == 15
    first = json.loads(Path("data/records.jsonl").read_text().splitlines()[0])
    assert first["payload"]["mst"] == "0012345678"
    assert first["source_parent"] == "10100"


def test_refresh_token_is_required_before_next_post(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = seeded(tmp_path)
    task = store.tasks()[0]
    store.db.close()
    spider = DnrrSpider(db=str(tmp_path / "data.db"))
    spider.active = task
    spider.session = {"epoch": "test", "token": "old", "token_name": "token", "code": "abc1234"}
    spider.busy = True
    monkeypatch.setattr(spider, "save_session", lambda: None)
    response = HtmlResponse(
        "https://tracuuhoadon.gdt.gov.vn/searchdnrrvpcqt.html",
        body=payload().encode(),
        encoding="utf-8",
    )
    requests = outputs(spider, spider.search_results(response))
    assert len(requests) == 1 and "/getnewtoken.html?" in requests[0].url
    assert spider.active["next_page"] == 2
    refreshed = HtmlResponse(requests[0].url, body=b'{"newToken":"new"}', encoding="utf-8")
    requests = list(spider.refreshed(refreshed))
    assert requests[0].method == "POST"
    assert b"token=new" in requests[0].body
    assert b"page=2" in requests[0].body


def test_resume_uses_cookie_and_rotates_token_before_catalog(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    spider = DnrrSpider(db=str(tmp_path / "test.db"))
    spider.session = {"token": "old", "token_name": "token"}
    request = spider.refresh()
    assert request.method == "GET" and "/getnewtoken.html?" in request.url


def test_refresh_failure_does_not_reopen_completed_query(tmp_path, monkeypatch):
    from scrapy.exceptions import CloseSpider

    from dnrrvp.middlewares import TrafficStop

    store = seeded(tmp_path)
    task = store.tasks()[0]
    save(store, task, tmp_path, 1)
    save(store, task, tmp_path, 2)
    store.db.close()
    spider = DnrrSpider(db=str(tmp_path / "data.db"))
    spider.active = task
    monkeypatch.setattr(spider, "save_session", lambda: None)
    with pytest.raises(CloseSpider):
        spider.failed(SimpleNamespace(value=TrafficStop("hourly_budget")))
    assert spider.store.summary()["tasks"]["complete"] == 1


def test_supervisor_respects_cooldown_and_does_not_auto_retry_access_denial():
    from dnrrvp.runner import decision

    summary = {"complete": False}
    assert decision(summary, "hourly_budget", 200, 100) == "cooldown"
    assert decision(summary, "hourly_budget", 200, 201) == "resume"
    assert decision(summary, "access_denied", 0, 201) == "operator_required"
    assert decision(summary, "captcha_rejected", 0, 201) == "manual_input_required"
    assert decision({"complete": True}, "finished", 0, 201) == "complete"


def test_null_page_with_positive_total_is_not_empty_and_retries_same_checkpoint(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    store = seeded(tmp_path)
    task = store.tasks()[0]
    store.db.close()
    spider = DnrrSpider(db=str(tmp_path / "data.db"))
    spider.active = task
    spider.session = {"epoch": "test", "token": "old", "token_name": "token", "code": "abc123"}
    monkeypatch.setattr(spider, "save_session", lambda: None)
    response = HtmlResponse(
        "https://tracuuhoadon.gdt.gov.vn/searchdnrrvpcqt.html",
        body=b'{"page":1,"records":16,"total":2,"list":null}',
        encoding="utf-8",
    )
    requests = outputs(spider, spider.search_results(response))
    assert "/getnewtoken.html?" in requests[0].url
    assert spider.pending == "reauth_check"
    assert spider.active["next_page"] == 1
    assert spider.store.summary()["records"] == 0
    refresh = HtmlResponse(requests[0].url, body=b'{"newToken":"new"}', encoding="utf-8")
    assert "/validcode.html" in list(spider.refreshed(refresh))[0].url


def test_supervisor_waits_for_deferred_units_instead_of_reporting_complete():
    from dnrrvp.runner import decision

    assert decision({"complete": False}, "unit_retries_pending", 200, 100) == "cooldown"
    assert decision({"complete": False}, "unit_retries_pending", 200, 201) == "resume"
    assert decision({"complete": False}, "unit_failures_remaining", 0, 201) == "operator_required"
