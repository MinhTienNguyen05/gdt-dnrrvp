import json
from types import SimpleNamespace

import pytest
from scrapy.exceptions import CloseSpider, DownloadFailedError
from scrapy.http import HtmlResponse

from dnrrvp.operations import audit, export
from dnrrvp.recovery import EXPECTED_FIELDS, next_window, parse_window, reconcile, save_window
from dnrrvp.reports import FIELDS, save_report
from dnrrvp.storage import Store
from tests.helpers import outputs
from tests.test_report_recovery import fixture


def item(name, tin):
    return {
        **dict.fromkeys(EXPECTED_FIELDS, None),
        "dtnt_ten": name,
        "dtnt_tin_ten": name,
        "dtnt_tin": tin,
        "ma_cqt": "10101",
        "so_qdinh": "QD-1",
        "ngay_quyetdinh": "01/01/2020",
        "ngay_dung_su_dung": "01/01/2020",
        "ngay_thong_bao": "",
        "tthai_bcao": "Active",
    }


def body(task, items, page=1, rows=50):
    return json.dumps(
        {
            "page": page,
            "rows": rows,
            "records": 4,
            "total": 1,
            "list": items,
            "idCqtCapTren": task["parent"],
            "idCqtQuanLy": task["child"],
            "paramSearch": {
                "cqtCuc": task["parent"],
                "cqtQl": task["child"],
                "page": str(page),
                "rows": str(rows),
                "tin": "",
            },
        }
    )


def seeded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Store()
    s.catalog("", [{"ma": "10100", "ten": "Parent"}])
    s.catalog("10100", [{"ma": "10101", "ten": "Child"}])
    s.plan(50)
    task = s.tasks()[0]
    one = item("Example", "0001")
    two = item("Other", "0002")
    p = tmp_path / "primary.json"
    p.write_text(body(task, [one]))
    from dnrrvp.parsing import results

    s.save(task, results(p.read_text(), 1, 50, allow_short=True), p, "test")
    s.status(task, "blocked", "reported_count_mismatch")
    report = fixture(
        monkeypatch,
        [
            [1.0, *["" if one[k] is None else one[k] for k in FIELDS]],
            [2.0, *["" if two[k] is None else two[k] for k in FIELDS]],
        ],
    )
    p = tmp_path / "report.zip"
    p.write_bytes(report)
    from dnrrvp.reports import parse_report

    save_report(s, task, p, parse_report(report))
    return s, task, one, two


def test_recovery_adds_full_json_and_reconciles_without_rewriting_pagination(tmp_path, monkeypatch):
    s, t, one, two = seeded(tmp_path, monkeypatch)
    assert not reconcile(s, t["id"])
    before = dict(s.db.execute("SELECT * FROM tasks").fetchone())
    p = tmp_path / "window.json"
    p.write_text(body(t, [one, two]))
    assert save_window(s, t, 1, 50, p) == 1
    assert reconcile(s, t["id"]) and s.summary()["complete"]
    after = dict(s.db.execute("SELECT * FROM tasks").fetchone())
    assert (
        after["status"] == "reconciled"
        and after["expected_records"] == before["expected_records"] == 4
    )
    assert after["next_page"] == before["next_page"] == 1
    assert s.summary()["records"] == 2 and s.summary()["primary_records"] == 1
    assert s.summary()["recovered_records"] == 1 and audit(s)["passed"]
    manifest = export(s)
    assert manifest["records"] == 2 and manifest["report_rows_not_matched_to_api"] == 0
    with s.db:
        s.db.execute("UPDATE recovery_items SET payload='{}'")
    assert not audit(s)["passed"]


def test_alternate_windows_resume_from_saved_queries_and_are_finite(tmp_path, monkeypatch):
    s, t, one, two = seeded(tmp_path, monkeypatch)
    assert next_window(s, t["id"]) == (1, 2)
    for size in (2, 1):
        page = 2 if size == 1 else 1
        assert next_window(s, t["id"]) == (page, size)
        p = tmp_path / f"{size}.json"
        p.write_text(body(t, [one], page=page, rows=size))
        assert save_window(s, t, page, size, p) == 0
    # The neighboring single-row window is the only bounded fallback left.
    assert next_window(s, t["id"]) == (1, 1)
    p = tmp_path / "neighbor.json"
    p.write_text(body(t, [one], page=1, rows=1))
    save_window(s, t, 1, 1, p)
    assert next_window(s, t["id"]) is None
    assert not reconcile(s, t["id"]) and not s.summary()["complete"]


@pytest.mark.parametrize(
    "change",
    [
        {"idCqtQuanLy": "wrong"},
        {"page": 2},
        {"rows": 35},
        {"list": [{"dtnt_tin": "1"}]},
        {"list": [item("X", "1")] * 51},
        {"list": [{**item("X", "1"), "ma_cqt": "wrong-unit"}]},
    ],
)
def test_recovery_rejects_wrong_scope_window_and_incomplete_rows(change):
    task = {"parent": "10100", "child": "10101"}
    value = json.loads(body(task, [item("X", "1")]))
    value.update(change)
    with pytest.raises(ValueError):
        parse_window(json.dumps(value), task, 1, 50)


def test_recovery_requires_duplicate_counts_not_just_matching_names(tmp_path, monkeypatch):
    s, t, one, two = seeded(tmp_path, monkeypatch)
    with s.db:
        s.db.execute(
            "UPDATE report_items SET payload=? WHERE ordinal=2",
            (json.dumps({k: one[k] for k in FIELDS}),),
        )
    assert not reconcile(s, t["id"])


def test_window_selection_covers_multiple_missing_tail_rows_before_singletons(
    tmp_path, monkeypatch
):
    s, t, _, _ = seeded(tmp_path, monkeypatch)
    with s.db:
        s.db.execute("UPDATE report_results SET count=79")
    monkeypatch.setattr("dnrrvp.recovery.missing_ordinals", lambda *_: [76, 77, 78, 79])
    monkeypatch.setattr("dnrrvp.recovery.uncovered_positions", lambda *_: [76, 77, 78, 79])
    assert next_window(s, t["id"]) == (2, 39)


def test_cached_window_with_inconsistent_totals_does_not_hide_unread_positions(
    tmp_path, monkeypatch
):
    from dnrrvp.recovery import uncovered_positions

    s, t, one, two = seeded(tmp_path, monkeypatch)
    value = json.loads(body(t, [one, two], rows=2))
    value["total"] = 3
    p = tmp_path / "cached.json"
    p.write_text(json.dumps(value))
    save_window(s, t, 1, 2, p)
    assert uncovered_positions(s, t["id"], 2) == [2]
    # Coverage comes from payload/Excel equality, not the position heuristic.
    assert reconcile(s, t["id"])


def test_html_error_window_is_split_before_retrying_the_same_region(tmp_path, monkeypatch):
    s, t, _, _ = seeded(tmp_path, monkeypatch)
    p = tmp_path / "error.html"
    p.write_text("<html>source error</html>")
    save_window(s, t, 1, 2, p, error="source_error_html")
    assert next_window(s, t["id"]) == (2, 1)


def test_recovery_rotates_a_hard_unit_without_replaying_its_window(tmp_path, monkeypatch):
    from collections import deque

    from dnrrvp.spiders.recovery import ApiRecoverySpider

    s, t, _, _ = seeded(tmp_path, monkeypatch)
    s.db.close()
    spider = ApiRecoverySpider()
    spider.active = t
    spider.unit_requests = 20
    spider.task_queue = deque()
    assert spider.next_recovery_window() is None
    assert len(spider.task_queue) == 1 and spider.task_queue[0]["id"] == t["id"]


def test_recovery_spider_serializes_post_refresh_and_keeps_original_checkpoint(
    tmp_path, monkeypatch
):
    from dnrrvp.spiders.recovery import ApiRecoverySpider

    s, t, one, two = seeded(tmp_path, monkeypatch)
    s.db.close()
    spider = ApiRecoverySpider()
    spider.session = {"token": "old", "token_name": "token", "epoch": "test", "code": "abc123"}
    monkeypatch.setattr(spider, "save_session", lambda: None)
    request = spider.next_catalog()
    assert request.method == "POST" and spider.busy
    response = HtmlResponse(
        request.url, body=body(t, [one, two], rows=2).encode(), encoding="utf-8"
    )
    refreshes = outputs(spider, spider.search_results(response))
    assert len(refreshes) == 1 and "/getnewtoken.html" in refreshes[0].url
    response = HtmlResponse(refreshes[0].url, body=b'{"newToken":"fresh"}', encoding="utf-8")
    assert not list(spider.refreshed(response))
    assert spider.session["token"] == "fresh" and spider.store.summary()["complete"]
    assert spider.store.db.execute("SELECT next_page FROM tasks").fetchone()[0] == 1


def test_recovery_network_failure_does_not_modify_checkpoint_or_commit_query(tmp_path, monkeypatch):
    from dnrrvp.spiders.recovery import ApiRecoverySpider

    s, t, one, two = seeded(tmp_path, monkeypatch)
    s.db.close()
    spider = ApiRecoverySpider()
    spider.session = {"token": "old", "token_name": "token", "epoch": "test", "code": "abc123"}
    monkeypatch.setattr(spider, "save_session", lambda: None)
    spider.next_catalog()
    before = tuple(spider.store.db.execute("SELECT * FROM tasks").fetchone())
    with pytest.raises(CloseSpider) as exc:
        spider.failed(SimpleNamespace(value=DownloadFailedError()))
    assert exc.value.reason == "network_retry"
    assert tuple(spider.store.db.execute("SELECT * FROM tasks").fetchone()) == before
    assert spider.store.db.execute("SELECT count(*) FROM recovery_queries").fetchone()[0] == 0


def test_recovery_primes_page_one_before_jumping_to_missing_page(tmp_path, monkeypatch):
    from urllib.parse import parse_qs

    from dnrrvp.spiders.recovery import ApiRecoverySpider

    s, t, one, two = seeded(tmp_path, monkeypatch)
    s.db.close()
    spider = ApiRecoverySpider()
    spider.session = {"token": "old", "token_name": "token", "epoch": "test", "code": "abc123"}
    monkeypatch.setattr(spider, "save_session", lambda: None)
    monkeypatch.setattr("dnrrvp.spiders.recovery.next_window", lambda *_: (2, 1))
    first = spider.next_catalog()
    assert parse_qs(first.body.decode())["page"] == ["1"]
    assert spider.is_priming
    response = HtmlResponse(
        first.url, body=body(t, [one], page=1, rows=1).encode(), encoding="utf-8"
    )
    refresh = outputs(spider, spider.search_results(response))[0]
    response = HtmlResponse(refresh.url, body=b'{"newToken":"fresh"}', encoding="utf-8")
    second = list(spider.refreshed(response))[0]
    assert parse_qs(second.body.decode())["page"] == ["2"] and not spider.is_priming
    response = HtmlResponse(
        second.url, body=body(t, [two], page=2, rows=1).encode(), encoding="utf-8"
    )
    refresh = outputs(spider, spider.search_results(response))[0]
    response = HtmlResponse(refresh.url, body=b'{"newToken":"fresh2"}', encoding="utf-8")
    assert not list(spider.refreshed(response))
    assert spider.store.summary()["complete"] and audit(spider.store)["passed"]


def test_explicit_cache_retry_preserves_response_history_and_never_reuses_ids(
    tmp_path, monkeypatch
):
    from dnrrvp.recovery import requeue_cached_windows

    s, t, one, two = seeded(tmp_path, monkeypatch)
    p = tmp_path / "old-error.html"
    p.write_text("<html>source error</html>")
    save_window(s, t, 1, 2, p, error="source_error_html")
    before = tuple(s.db.execute("SELECT * FROM tasks").fetchone())
    assert requeue_cached_windows(s) == 1
    assert tuple(s.db.execute("SELECT * FROM tasks").fetchone()) == before
    assert s.db.execute("SELECT count(*) FROM recovery_query_history").fetchone()[0] == 1
    p = tmp_path / "recovered.json"
    p.write_text(body(t, [one, two], rows=2))
    save_window(s, t, 1, 2, p)
    assert s.db.execute("SELECT id FROM recovery_queries").fetchone()[0] == 2
    assert audit(s)["passed"]


def test_report_without_tax_id_does_not_collapse_distinct_api_taxpayers(tmp_path, monkeypatch):
    import hashlib

    s, t, one, _ = seeded(tmp_path, monkeypatch)
    other = item("Example", "0002")
    raw = fixture(monkeypatch, [[1.0, *["" if one[k] is None else one[k] for k in FIELDS]]])
    report = tmp_path / "report.zip"
    report.write_bytes(raw)
    with s.db:
        s.db.execute("DELETE FROM report_items WHERE ordinal=2")
        s.db.execute(
            "UPDATE report_results SET count=1,raw_sha256=?", (hashlib.sha256(raw).hexdigest(),)
        )
    p = tmp_path / "distinct.json"
    p.write_text(body(t, [one, other], rows=2))
    save_window(s, t, 1, 2, p)
    assert reconcile(s, t["id"]) and s.summary()["records"] == 2
    assert audit(s)["passed"]
    event = json.loads(
        s.db.execute("SELECT detail FROM events WHERE kind='unit_reconciled'").fetchone()[0]
    )
    assert event["additional_distinct_taxpayers"] == 1


def test_search_boundary_includes_distinct_taxpayers_hidden_by_report_columns(
    tmp_path, monkeypatch
):
    s, t, one, _ = seeded(tmp_path, monkeypatch)
    duplicate_name = item("Example", "0003")
    p = tmp_path / "same-visible-name.json"
    p.write_text(body(t, [one, duplicate_name], rows=2))
    save_window(s, t, 1, 2, p)
    assert not reconcile(s, t["id"])
    assert next_window(s, t["id"]) == (1, 3)


def test_tax_filter_rejects_rows_from_another_taxpayer():
    task = {"parent": "10100", "child": "10101"}
    value = json.loads(body(task, [item("Other", "0000000003")]))
    value["paramSearch"]["tin"] = "0000000002"
    with pytest.raises(ValueError, match="recovery_tax_scope_mismatch"):
        parse_window(json.dumps(value), task, 1, 50, "0000000002")


@pytest.mark.parametrize("page,rows", [(1, 50), (2, 1)])
def test_tax_recovery_keeps_unfiltered_window_and_recovers_full_official_payload(
    tmp_path, monkeypatch, page, rows
):
    from urllib.parse import parse_qs

    from dnrrvp.spiders.tax_recovery import TaxRecoverySpider

    s, t, one, _ = seeded(tmp_path, monkeypatch)
    p = tmp_path / "unfiltered.json"
    p.write_text(body(t, [one]))
    save_window(s, t, 1, 50, p)
    before = tuple(s.db.execute("SELECT next_page,rows,expected_records FROM tasks").fetchone())
    s.db.close()
    hints = tmp_path / "hints.json"
    hints.write_text(
        json.dumps(
            [
                {
                    "task_id": t["id"],
                    "tax_id": "0000000002",
                    "source": "https://example.org/hint",
                    "page": page,
                    "rows": rows,
                }
            ]
        )
    )
    spider = TaxRecoverySpider(tax_hints=str(hints))
    spider.session = {"token": "old", "token_name": "token", "epoch": "test", "code": "abc123"}
    monkeypatch.setattr(spider, "save_session", lambda: None)
    request = spider.next_catalog()
    assert parse_qs(request.body.decode())["mstNhaIn"] == ["0000000002"]
    assert parse_qs(request.body.decode())["page"] == [str(page)]
    value = json.loads(body(t, [item("Other", "0000000002")], page=page, rows=rows))
    value["paramSearch"]["tin"] = "0000000002"
    response = HtmlResponse(request.url, body=json.dumps(value).encode(), encoding="utf-8")
    refresh = outputs(spider, spider.search_results(response))[0]
    response = HtmlResponse(refresh.url, body=b'{"newToken":"fresh"}', encoding="utf-8")
    assert not list(spider.refreshed(response))
    assert spider.store.summary()["complete"] and spider.store.summary()["records"] == 2
    assert spider.store.db.execute("SELECT count(*) FROM recovery_queries").fetchone()[0] == 2
    assert (
        tuple(
            spider.store.db.execute("SELECT next_page,rows,expected_records FROM tasks").fetchone()
        )
        == before
    )
    assert audit(spider.store)["passed"]


def test_legacy_recovery_query_migration_retains_ids_and_allows_tax_filter(tmp_path):
    import sqlite3

    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE recovery_queries(id INTEGER PRIMARY KEY,task_id TEXT,page INTEGER,rows INTEGER,raw_path TEXT,raw_sha256 TEXT,error TEXT,fetched_at TEXT,UNIQUE(task_id,page,rows))"
        )
        db.execute(
            "INSERT INTO recovery_queries VALUES(17,'10100/10101',1,50,'raw','sha',NULL,'time')"
        )
    s = Store(path)
    assert s.db.execute("SELECT id,tax_hint FROM recovery_queries").fetchone()[:] == (17, "")
    with s.db:
        s.db.execute(
            "INSERT INTO recovery_queries(id,task_id,page,rows,tax_hint) VALUES(18,'10100/10101',1,50,'0000000002')"
        )
    assert s.db.execute("SELECT count(*) FROM recovery_queries").fetchone()[0] == 2


def test_combined_export_keeps_missing_report_rows_explicitly_partial(tmp_path, monkeypatch):
    import csv

    s, t, one, two = seeded(tmp_path, monkeypatch)
    manifest = export(s)
    assert manifest["records"] == 1 and manifest["combined_records"] == 2
    assert manifest["missing_api_records"] == 1
    combined = [
        json.loads(line) for line in (tmp_path / "data/records_all.jsonl").read_text().splitlines()
    ]
    assert [r["record_completeness"] for r in combined] == ["full_api", "report_only"]
    partial = combined[1]
    assert partial["payload"]["dtnt_ten"] == "Other"
    assert set(partial["payload"]) == EXPECTED_FIELDS
    assert all(partial["payload"][key] is None for key in partial["missing_api_fields"])
    assert (
        "dtnt_tin" in partial["missing_api_fields"] and partial["source_method"] == "excel_fallback"
    )
    with (tmp_path / "data/records_missing_api.csv").open(encoding="utf-8-sig") as source:
        row = next(csv.DictReader(source))
        assert row["dtnt_tin"] == "" and row["record_completeness"] == "report_only"
