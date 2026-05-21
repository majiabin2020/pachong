"""PachongCrawler - thin orchestrator composing modular components.

This is the main entry point. It creates and wires together:
- PageFetcher (StealthyFetcher + requests.Session)
- ProxyPool (domain-level cooldown)
- CookiePool (rotation + invalidation)
- OutputWriter (batched Excel, JSONL, SQLite)
- Platform instances (one per supported platform)

Backward-compatible: same constructor signature and crawl_X methods as before.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
from typing import Any, List, Dict, Optional

from pachong.config import DEFAULT_CONFIG
from pachong.fetcher import PageFetcher
from pachong.proxy import ProxyPool
from pachong.cookie import (
    CookiePool,
    get_cookie_guide as _get_cookie_guide,
    validate_cookie as _validate_cookie,
)
from pachong.output import OutputWriter
from pachong.platforms import PLATFORM_REGISTRY

logger = logging.getLogger("pachong")
logger.addHandler(logging.NullHandler())


class PachongCrawler:
    """Multi-platform crawler with anti-scraping protection.

    Composes modular components for fetching, proxy management, cookie rotation,
    and output. Exposes backward-compatible crawl_X methods for each platform.

    Usage:
        # Synchronous usage
        config = {'min_delay': 5, 'max_delay': 15, 'cookie_pool': ['...']}
        crawler = PachongCrawler(config)
        results = crawler.run(crawler.crawl_xiaohongshu, ['AI', '机器学习'])
        asyncio.run(crawler.close())

        # Async context manager usage
        async with PachongCrawler(config) as crawler:
            results = await crawler.crawl_xiaohongshu(['AI'])
    """

    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}

        # Merge with defaults (deep copy to avoid sharing nested dicts)
        merged = copy.deepcopy(DEFAULT_CONFIG)
        merged.update(self.config)
        self.config = merged

        self._validate_config()

        # Setup logging
        log_level = self.config.get("log_level", "INFO")
        self._setup_logging(log_level)

        # Create components
        self._fetcher = PageFetcher(
            use_stealth=self.config.get("use_stealth", True),
            max_retries=self.config.get("max_retries", 3),
            respect_robots=self.config.get("respect_robots", True),
            chrome_path=self.config.get("chrome_path"),
            min_delay=self.config.get("min_delay", 5),
            max_delay=self.config.get("max_delay", 15),
        )

        self._proxy_pool = ProxyPool(
            proxies=self.config.get("proxies", []),
            custom_getter=self.config.get("custom_proxy_getter"),
        )

        self._cookie_pool = CookiePool(
            cookies=self.config.get("cookie_pool", []),
        )

        output_config = self.config.get("output", {})
        self._output = OutputWriter(
            output_dir=output_config.get("output_dir", "./output"),
            formats=output_config.get("formats", ["excel"]),
        )

        # Create platform instances
        self._platforms: Dict[str, object] = {}
        self._init_platforms()

        # Expose commonly accessed attributes for backward compat
        self.output_formats = self.config.get("output", {}).get("formats", ["excel"])
        self.output_dir = self.config.get("output", {}).get("output_dir", "./output")

    def __repr__(self) -> str:
        return "PachongCrawler(platforms=%s)" % list(self._platforms.keys())

    async def __aenter__(self) -> "PachongCrawler":
        """Enter async context manager."""
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Exit async context manager and cleanup resources."""
        await self.close()

    def _validate_config(self) -> None:
        """Validate config values and warn on issues."""
        c = self.config
        if c.get("min_delay", 0) > c.get("max_delay", 0):
            logger.warning(
                "[Config] min_delay (%s) > max_delay (%s), swapping",
                c["min_delay"],
                c["max_delay"],
            )
            c["min_delay"], c["max_delay"] = c["max_delay"], c["min_delay"]
        if c.get("max_retries", 0) < 1:
            logger.warning("[Config] max_retries < 1, setting to 1")
            c["max_retries"] = 1
        valid_formats = {"excel", "jsonl", "sqlite", "csv", "json"}
        output_formats = c.get("output", {}).get("formats", [])
        for fmt in output_formats:
            if fmt not in valid_formats:
                logger.warning(
                    "[Config] Unknown output format: '%s'. Valid: %s",
                    fmt,
                    valid_formats,
                )

    def _setup_logging(self, log_level: str) -> None:
        """Configure root logger with formatted StreamHandler."""
        level = getattr(logging, log_level.upper(), logging.INFO)
        logger.setLevel(level)
        if not logger.handlers or all(
            isinstance(h, logging.NullHandler) for h in logger.handlers
        ):
            handler = logging.StreamHandler()
            formatter = logging.Formatter(
                "%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"
            )
            handler.setFormatter(formatter)
            logger.handlers = [handler]

    def _init_platforms(self) -> None:
        """Initialize all platform crawlers."""
        kwargs = {
            "fetcher": self._fetcher,
            "output": self._output,
            "cookie_pool": self._cookie_pool,
            "proxy_pool": self._proxy_pool,
            "config": self.config,
        }
        for name, cls in PLATFORM_REGISTRY.items():
            self._platforms[name] = cls(**kwargs)

    def _get_platform(self, name: str) -> object:
        """Get a platform instance by name."""
        if name not in self._platforms:
            raise ValueError(
                "Unknown platform: %s. Available: %s"
                % (name, ", ".join(PLATFORM_REGISTRY.keys()))
            )
        return self._platforms[name]

    def __getattr__(self, name: str) -> Any:
        """Dynamically generate crawl_X methods for each registered platform."""
        if name.startswith("crawl_"):
            platform = name[6:]
            if platform in self._platforms:

                async def crawl_method(urls_or_keywords: List[str]) -> List[Dict]:
                    return await self._get_platform(platform).crawl(urls_or_keywords)

                crawl_method.__name__ = name
                crawl_method.__qualname__ = "PachongCrawler.%s" % name
                return crawl_method
        raise AttributeError(
            "'%s' object has no attribute '%s'" % (type(self).__name__, name)
        )

    # ------------------------------------------------------------------
    # Backward-compatible static methods
    # ------------------------------------------------------------------

    @staticmethod
    def get_cookie_guide(platform: str) -> None:
        """Print detailed cookie acquisition steps for the given platform."""
        _get_cookie_guide(platform)

    @staticmethod
    def validate_cookie(platform: str, cookie: str) -> Dict:
        """Validate that a cookie string contains required fields for a platform."""
        return _validate_cookie(platform, cookie)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def close(self) -> None:
        """Flush output buffers and close connections."""
        self._output.flush()
        await self._fetcher.close()

    def run(self, crawler_method: Any, *args: Any, **kwargs: Any) -> List[Dict]:
        """Synchronous wrapper to run async crawler.

        Handles the case where an event loop is already running (e.g., Jupyter).

        Usage: crawler.run(crawler.crawl_xiaohongshu, ['keyword'])
        """
        if inspect.isfunction(crawler_method) and not inspect.ismethod(crawler_method):
            coro = crawler_method(self, *args, **kwargs)
        else:
            coro = crawler_method(*args, **kwargs)

        # Check if there's already a running event loop
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # We're inside an existing event loop (e.g., Jupyter)
            # Use nest_asyncio if available, otherwise raise helpful error
            try:
                import nest_asyncio

                nest_asyncio.apply()
                return asyncio.run(coro)
            except ImportError:
                raise RuntimeError(
                    "Cannot run crawler inside an existing event loop. "
                    "Either:\n"
                    "1. Use 'async with PachongCrawler(config) as crawler:' and await directly\n"
                    "2. Install nest_asyncio: pip install nest_asyncio\n"
                    "3. Run from a non-async context"
                )
        else:
            # No running loop, use asyncio.run()
            return asyncio.run(coro)

    async def run_async(
        self, crawler_method: Any, *args: Any, **kwargs: Any
    ) -> List[Dict]:
        """Async version of run() for use inside existing event loops.

        Usage: await crawler.run_async(crawler.crawl_xiaohongshu, ['keyword'])
        """
        if inspect.isfunction(crawler_method) and not inspect.ismethod(crawler_method):
            return await crawler_method(self, *args, **kwargs)
        return await crawler_method(*args, **kwargs)
