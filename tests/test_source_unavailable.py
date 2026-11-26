import pytest

from dnrrvp.operations import audit
from dnrrvp.storage import Store
from tests.test_dnrrvp import save, seeded


def block_second_unit(store, tmp_path):
    first = store.tasks()[0]
    save(store, first, tmp_path, 1)
    save(store, first, tmp_path, 2)
    failed = store.tasks()[0]
    store.defer(failed, "source_error_html")
    with store.db:
        store.db.execute("UPDATE tasks SET status='blocked',attempts=3 WHERE id=?", (failed["id"],))
    return failed


def test_source_unavailable_is_explicit_exception_not_complete(tmp_path):
    store = seeded(tmp_path)
    failed = block_second_unit(store, tmp_path)
    before = store.summary()["records"]
    assert not store.summary()["complete"] and not store.summary()["complete_with_exceptions"]
    marked = store.mark_source_unavailable([failed["id"]], "retried 3 times, web also errors")
    assert marked[0]["task"] == failed["id"]
    summary = store.summary()
    assert summary["records"] == before
    assert not summary["complete"]
    assert summary["complete_with_exceptions"]
    assert [e["id"] for e in summary["exceptions"]] == [failed["id"]]
    assert "source_error_html" in summary["exceptions"][0]["error"]
    assert store.tasks() == []
    assert audit(store)["passed"]


def test_mark_requires_blocked_unit_and_reason(tmp_path):
    store = seeded(tmp_path)
    task = store.tasks()[0]
    with pytest.raises(ValueError, match="unit_not_blocked"):
        store.mark_source_unavailable([task["id"]], "x")
    with pytest.raises(ValueError, match="reason_required"):
        store.mark_source_unavailable([task["id"]], " ")
    with pytest.raises(ValueError, match="unknown_unit"):
        store.mark_source_unavailable(["nope"], "x")
