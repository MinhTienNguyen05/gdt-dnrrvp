import json
from pathlib import Path

import pytest

from dnrrvp.operations import audit
from dnrrvp.parsing import results
from dnrrvp.resilience import restart_policy
from dnrrvp.storage import Store
from tests.test_dnrrvp import save, seeded
from tests.test_integration import run


def test_transport_failures_restart_with_persisted_exponential_backoff():
    state = {}
    for attempt in range(1, 7):
        state = restart_policy("network_retry", 3, 1, 100, state, 1000)
        assert state["failures"] == attempt
        assert state["until"] > 1000
        assert state["operator_required"] == (attempt > 5)
    progressed = restart_policy("network_retry", 3, 1, 101, state, 2000)
    assert progressed["failures"] == 1 and not progressed["operator_required"]
    assert restart_policy("SyntaxError", 2, 1, 101, {}, 0)["operator_required"]
    assert not restart_policy("server_cooldown", 3, 1, 101, {}, 0)["operator_required"]


def test_page_size_upgrade_never_changes_committed_pagination(tmp_path):
    store = seeded(tmp_path)
    task = store.tasks()[0]
    save(store, task, tmp_path)
    store.plan(50)
    sizes = dict(store.db.execute("SELECT id,rows FROM tasks"))
    assert sizes[task["id"]] == 15
    assert sizes["10100/10101"] == 50
    assert audit(store)["passed"]


def test_50_rows_needs_fewer_posts_for_the_same_records(tmp_path):
    slow = tmp_path / "slow"
    slow.mkdir()
    fast = tmp_path / "fast"
    fast.mkdir()
    assert run(slow, rows=15).returncode == 0
    assert run(fast, rows=50).returncode == 0
    slow_store = Store(slow / "data/dnrrvp.sqlite3")
    fast_store = Store(fast / "data/dnrrvp.sqlite3")
    assert slow_store.summary()["records"] == fast_store.summary()["records"] == 32
    slow_data = {r[0] for r in slow_store.db.execute("SELECT payload FROM items")}
    fast_data = {r[0] for r in fast_store.db.execute("SELECT payload FROM items")}
    assert slow_data == fast_data
    assert json.loads((slow / "server-state.json").read_text())["posts"] == 4
    assert json.loads((fast / "server-state.json").read_text())["posts"] == 2
    assert audit(fast_store)["passed"]


def test_post_timeout_resumes_with_new_token_without_dropping_records(tmp_path):
    failed = run(tmp_path, timeout=True)
    assert failed.returncode == 3, failed.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["records"] == 0
    assert store.db.execute("SELECT next_page FROM tasks WHERE id='10100/10100'").fetchone()[0] == 1
    state = json.loads((tmp_path / "server-state.json").read_text())
    assert state["consumed"] and state["timedout"]
    # Advance only the fake server's cooldown, never a production rate budget.
    with store.db:
        store.db.execute("UPDATE traffic_state SET until=0")
    resumed = run(tmp_path, timeout=True)
    assert resumed.returncode == 0, resumed.stderr
    assert store.summary()["records"] == 32
    assert store.summary()["complete"]
    assert audit(store)["passed"]


def test_null_zero_result_requires_two_reads_and_authentication(tmp_path):
    result = run(tmp_path, rows=50, empty=True)
    assert result.returncode == 0, result.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["complete"]
    assert store.summary()["records"] == 16
    page = store.db.execute("SELECT verification FROM pages WHERE task_id='10100/10100'").fetchone()
    proof = json.loads(page[0])
    assert set(proof) == {"witness", "authentication"}
    assert json.loads((tmp_path / "server-state.json").read_text())["posts"] == 3
    assert audit(store)["passed"]
    Path(proof["witness"]["path"]).write_text("{}")
    assert not audit(store)["passed"]


def test_short_source_page_is_saved_without_false_completion_or_retry_loop(tmp_path):
    first = run(tmp_path, short=True, rows=50)
    assert first.returncode == 0, first.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["records"] == 18
    assert not store.summary()["complete"]
    task = store.db.execute("SELECT * FROM tasks WHERE id='10100/10100'").fetchone()
    assert task["next_page"] == 1 and task["error"] == "reported_count_mismatch"
    assert audit(store)["passed"]
    for attempt in (2, 3):
        with store.db:
            store.db.execute("UPDATE tasks SET retry_at=0 WHERE status='retry'")
        assert run(tmp_path, short=True, rows=50).returncode == 0
        task = store.db.execute("SELECT * FROM tasks WHERE id='10100/10100'").fetchone()
        assert task["attempts"] == attempt
    assert task["status"] == "blocked" and store.summary()["records"] == 18


def test_short_page_budget_is_a_hard_limit(tmp_path):
    limited = run(tmp_path, short=True, rows=50, max_pages=1)
    assert limited.returncode == 0, limited.stderr
    store = Store(tmp_path / "data/dnrrvp.sqlite3")
    assert store.summary()["pages"] == 1
    assert store.summary()["tasks"] == {"pending": 1, "retry": 1}


def test_retry_never_replaces_saved_data_with_fewer_rows(tmp_path):
    store = seeded(tmp_path)
    task = store.tasks()[0]
    body = {
        "page": 1,
        "records": 4,
        "total": 1,
        "list": [{"dtnt_tin_ten": "A"}, {"dtnt_tin_ten": "B"}],
    }
    raw = tmp_path / "partial.json"
    raw.write_text(json.dumps(body))
    store.save(task, results(raw.read_text(), 1, 15, allow_short=True), str(raw), "session")
    body["list"].pop()
    raw2 = tmp_path / "shorter.json"
    raw2.write_text(json.dumps(body))
    with pytest.raises(ValueError, match="page_content_changed"):
        store.save(task, results(raw2.read_text(), 1, 15, allow_short=True), str(raw2), "session")
    assert store.summary()["records"] == 2
    assert audit(store)["passed"]
