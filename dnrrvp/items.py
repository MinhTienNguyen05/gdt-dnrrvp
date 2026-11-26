"""Atomic batches of source rows passed from spiders to the item pipeline.

A batch preserves the original API fields and lets SQLite commit all rows and
the pagination checkpoint together. Normalized record exports use ``export``.
"""

import asyncio

import scrapy


class DnrrvpItem(scrapy.Item):
    kind = scrapy.Field()
    task = scrapy.Field()
    data = scrapy.Field()
    raw_path = scrapy.Field()
    session = scrapy.Field()
    page = scrapy.Field()
    rows = scrapy.Field()
    error = scrapy.Field()
    tax_hint = scrapy.Field()
    persistence_error = scrapy.Field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._completion = asyncio.get_running_loop().create_future()

    async def persisted(self):
        """Wait for the pipeline before advancing a one-use search token."""
        return await self._completion

    def acknowledge(self, result=None, error=None):
        if not self._completion.done():
            if error is not None:
                self._completion.set_exception(error)
            else:
                self._completion.set_result(result)
