"""Protect the shared session for both scrapy crawl and the supervisor CLI."""

from pathlib import Path

from scrapy import signals

from dnrrvp import locking as fcntl


class CrawlLockExtension:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = open(path, "a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise RuntimeError(
                "Another DN crawler is already using this session/database"
            ) from None

    @classmethod
    def from_crawler(cls, crawler):
        extension = cls(crawler.settings.get("DN_CRAWL_LOCK", "data/crawl.lock"))
        crawler.signals.connect(extension.close, signal=signals.engine_stopped)
        return extension

    def close(self):
        self.lock.close()
