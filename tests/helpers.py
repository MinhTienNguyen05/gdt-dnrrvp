"""Drive callbacks through the same persistence pipeline in isolated unit tests."""

import asyncio
import inspect
from types import SimpleNamespace

from dnrrvp.items import DnrrvpItem
from dnrrvp.pipelines import DnrrvpPipeline


def outputs(spider, callback):
    if not inspect.isasyncgen(callback):
        return list(callback)

    async def collect():
        pipeline = DnrrvpPipeline.from_crawler(SimpleNamespace(spider=spider))
        requests = []
        async for value in callback:
            if isinstance(value, DnrrvpItem):
                pipeline.process_item(value)
            else:
                requests.append(value)
        return requests

    return asyncio.run(collect())
