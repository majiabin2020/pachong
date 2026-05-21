"""Pachong - Multi-platform Chinese websites crawler.

A web crawler for mainstream Chinese platforms including WeChat, Xiaohongshu,
Douyin, Kuaishou, Taobao, JD, Bilibili, etc., using Scrapling StealthyFetcher
to bypass anti-crawler mechanisms.

Usage:
    from pachong import PachongCrawler

    config = {'min_delay': 5, 'max_delay': 15, 'cookie_pool': ['...']}
    crawler = PachongCrawler(config)
    results = crawler.run(crawler.crawl_bilibili, ['AI'])
    asyncio.run(crawler.close())

    # Or use async context manager
    async with PachongCrawler(config) as crawler:
        results = await crawler.crawl_bilibili(['AI'])

Advanced Features:
    # Typed configuration
    from pachong.config_models import PachongConfig
    config = PachongConfig(min_delay=5, max_delay=15)
    crawler = PachongCrawler(config.to_dict())

    # Automated cookie acquisition
    from pachong.auto_cookie import AutoCookie
    auto = AutoCookie()
    cookie = await auto.get_cookie('xiaohongshu')

    # Data cleaning
    from pachong.cleaner import DataCleaner
    cleaner = DataCleaner()
    cleaned = cleaner.clean_batch(results)

    # Monitoring
    from pachong.monitor import CrawlMonitor
    monitor = CrawlMonitor()
    monitor.start()
    stats = monitor.get_stats()

    # Checkpoint/Resume
    from pachong.checkpoint import CheckpointManager
    checkpoint = CheckpointManager(platform='xiaohongshu')
    checkpoint.load()
    seen_urls = checkpoint.get_seen_urls()

    # Graceful shutdown
    from pachong.shutdown import GracefulShutdown
    shutdown = GracefulShutdown()
    shutdown.register(crawler.close)
    shutdown.install()
"""

from pachong.crawler import PachongCrawler
from pachong.cookie import get_cookie_guide, validate_cookie, CookiePoolExhausted
from pachong.cleaner import DataCleaner, clean_batch
from pachong.monitor import CrawlMonitor, get_monitor
from pachong.checkpoint import CheckpointManager
from pachong.config_models import PachongConfig, OutputConfig
from pachong.shutdown import GracefulShutdown

__version__ = "2.6.0"
__all__ = [
    "PachongCrawler",
    "get_cookie_guide",
    "validate_cookie",
    "CookiePoolExhausted",
    "DataCleaner",
    "clean_batch",
    "CrawlMonitor",
    "get_monitor",
    "CheckpointManager",
    "PachongConfig",
    "OutputConfig",
    "GracefulShutdown",
]
