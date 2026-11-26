"""Persist source batches atomically, before a spider advances its checkpoint."""

from pathlib import Path

from dnrrvp.items import DnrrvpItem
from dnrrvp.recovery import save_window
from dnrrvp.reports import save_report


class DnrrvpPipeline:
    def __init__(self, crawler):
        self.crawler = crawler

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def process_item(self, item):
        if not isinstance(item, DnrrvpItem):
            return item
        store = self.crawler.spider.store
        try:
            if item["kind"] == "page":
                result = store.save(item["task"], item["data"], item["raw_path"], item["session"])
            elif item["kind"] == "report":
                result = save_report(
                    store, item["task"], item["raw_path"], item["data"], item.get("error")
                )
            elif item["kind"] == "window":
                result = save_window(
                    store,
                    item["task"],
                    item["page"],
                    item["rows"],
                    item["raw_path"],
                    error=item.get("error"),
                    tax_hint=item.get("tax_hint", ""),
                )
            elif item["kind"] == "portal":
                result = self.crawler.spider.jobs.save(
                    item["task"],
                    Path(item["raw_path"]).read_bytes(),
                    item["rows"],
                    proof=item.get("data"),
                )
            elif item["kind"] == "portal_detail_grid":
                result = self.crawler.spider.jobs.save_nested(
                    item["task"], Path(item["raw_path"]).read_bytes(), item["rows"]
                )
            elif item["kind"] == "document":
                value = item["data"]
                result = self.crawler.spider.documents.finish(
                    item["task"], value["status"], value.get("result"), value.get("error")
                )
            else:
                raise RuntimeError(f"Unknown source batch kind: {item['kind']}")
        except ValueError as exc:
            # Expected source/checkpoint inconsistencies are handled by the
            # spider's existing bounded recovery, without a false successful save.
            item["persistence_error"] = str(exc)
            item.acknowledge(error=exc)
        except Exception as exc:
            item.acknowledge(error=exc)
            raise
        else:
            item.acknowledge(result)
        return item
