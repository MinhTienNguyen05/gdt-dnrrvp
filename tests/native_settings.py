"""Offline settings for exercising the real scrapy command-line entry point."""

import scrapy.downloadermiddlewares.cookies as cookies
from tldextract import TLDExtract

from dnrrvp.settings import *  # noqa: F403

cookies._split_domain = TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
)
SPIDER_MODULES = ["tests.fake"]
DOWNLOAD_HANDLERS = {"https": "tests.fake.FakeHandler"}
DOWNLOAD_DELAY = 0
DOWNLOAD_DELAY_JITTER = 0
AUTOTHROTTLE_ENABLED = False
DN_BATCH_SIZE = 0
LOG_LEVEL = "ERROR"
