BOT_NAME = "dnrrvp"
SPIDER_MODULES = ["dnrrvp.spiders"]
NEWSPIDER_MODULE = "dnrrvp.spiders"
FEED_EXPORT_ENCODING = "utf-8"
USER_AGENT = "curl/8.7.1"
ROBOTSTXT_OBEY = True
CONCURRENT_REQUESTS = 1
CONCURRENT_REQUESTS_PER_DOMAIN = 1
DOWNLOAD_DELAY = 1
DOWNLOAD_DELAY_JITTER = 0.5
DOWNLOAD_TIMEOUT = 60
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 1
AUTOTHROTTLE_MAX_DELAY = 60
AUTOTHROTTLE_TARGET_CONCURRENCY = 1
COOKIES_ENABLED = True
# A POST can consume its one-use token even if the response is lost. Recover
# the token explicitly on restart, never blindly replay a request in middleware.
RETRY_ENABLED = False
DOWNLOADER_MIDDLEWARES = {"dnrrvp.middlewares.TrafficMiddleware": 560}
ITEM_PIPELINES = {"dnrrvp.pipelines.DnrrvpPipeline": 300}
EXTENSIONS = {"dnrrvp.extensions.CrawlLockExtension": 100}
DN_REQUESTS_PER_HOUR = 1200
DN_MAX_REQUESTS = 0
DN_FAILURE_LIMIT = 3
DN_BATCH_SIZE = 100
DN_BATCH_REST = 30
TELNETCONSOLE_ENABLED = False
REMOTE_CONTROL_ENABLED = False
LOG_LEVEL = "INFO"
# Callback generator semantics are covered by tests; avoid runtime source-file
# introspection when an editor updates files during a long-running crawl.
WARN_ON_GENERATOR_RETURN_VALUE = False
