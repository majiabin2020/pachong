import asyncio
import random
import time
import json
import os
import sqlite3
from datetime import datetime
from typing import List, Dict, Optional, Union, Callable, Set
from urllib.robotparser import RobotFileParser

import openpyxl
import requests
from bs4 import BeautifulSoup
from scrapling import StealthyFetcher, FetchMode
from playwright.async_api import Browser, Page, async_playwright

# Default configuration
DEFAULT_MIN_DELAY = 5
DEFAULT_MAX_DELAY = 15
DEFAULT_OUTPUT_DIR = "./output"


class PachongCrawler:
    """Multi-platform crawler with anti-scraping protection.

    Defaults to StealthyFetcher for maximum compatibility with anti-scraping systems.
    Supports multiple proxy strategies, cookie pools, and output formats.
    """

    def __init__(self, config: Optional[Dict] = None):
        """Initialize crawler with configuration."""
        self.config = config or {}

        # Core settings
        self.min_delay = self.config.get('min_delay', DEFAULT_MIN_DELAY)
        self.max_delay = self.config.get('max_delay', DEFAULT_MAX_DELAY)
        self.respect_robots = self.config.get('respect_robots', True)
        self.enable_deduplication = self.config.get('enable_deduplication', True)
        self.use_stealth = self.config.get('use_stealth', True)  # Default True
        self.chrome_path = self.config.get('chrome_path', None)  # Optional system Chrome path

        # Proxy configuration
        self.proxies: List[str] = self.config.get('proxies', [])
        self.proxy_provider = self.config.get('proxy_provider', None)
        self.custom_proxy_getter: Optional[Callable[[], str]] = self.config.get('custom_proxy_getter', None)
        self._proxy_index = 0
        self._failed_proxies: Dict[str, float] = {}  # proxy -> fail_time

        # Cookie configuration
        self.cookie_pool: List[str] = self.config.get('cookie_pool', [])
        self._cookie_index = 0
        self._invalid_cookies: Set[str] = set()

        # Output configuration
        output_config = self.config.get('output', {})
        self.output_formats: List[str] = output_config.get('formats', ['excel'])
        self.output_dir = output_config.get('output_dir', DEFAULT_OUTPUT_DIR)

        # State
        self._browser: Optional[Browser] = None
        self._fetcher: Optional[StealthyFetcher] = None
        self._seen_urls: Set[str] = set()
        self._results: List[Dict] = []

        # Initialize
        self._setup_output_dir()
        self._load_seen_urls()

    def _setup_output_dir(self) -> None:
        """Create output directory if it doesn't exist."""
        if not os.path.exists(self.output_dir):
            os.makedirs(self.output_dir)

    def _load_seen_urls(self) -> None:
        """Load already seen URLs for deduplication."""
        pass  # Will implement later

    async def _random_delay(self) -> None:
        """Random delay between requests."""
        delay = random.uniform(self.min_delay, self.max_delay)
        await asyncio.sleep(delay)

    def _get_next_proxy(self) -> Optional[str]:
        """Get next proxy from rotation, skipping recently failed ones.

        Order of precedence: custom_getter -> provider -> static list
        """
        # Custom getter has highest priority
        if self.custom_proxy_getter:
            try:
                return self.custom_proxy_getter()
            except Exception:
                pass

        # Proxy provider (API-based) not yet implemented, will add later
        # For now fall back to static list

        if not self.proxies:
            return None

        # Try to find a working proxy
        attempts = 0
        while attempts < len(self.proxies):
            self._proxy_index = (self._proxy_index + 1) % len(self.proxies)
            proxy = self.proxies[self._proxy_index]

            # Check if proxy is in cooldown
            if proxy in self._failed_proxies:
                fail_time = self._failed_proxies[proxy]
                # Cooldown for 10 minutes
                if time.time() - fail_time < 600:
                    attempts += 1
                    continue
                else:
                    # Remove from failed after cooldown
                    del self._failed_proxies[proxy]

            return proxy

        return None

    def _mark_proxy_failed(self, proxy: str) -> None:
        """Mark proxy as failed, will retry after 10 minutes cooldown."""
        if proxy:
            self._failed_proxies[proxy] = time.time()

    def _get_next_cookie(self) -> Optional[str]:
        """Get next cookie from rotation pool."""
        if not self.cookie_pool:
            return None

        attempts = 0
        while attempts < len(self.cookie_pool):
            self._cookie_index = (self._cookie_index + 1) % len(self.cookie_pool)
            cookie = self.cookie_pool[self._cookie_index]

            if cookie in self._invalid_cookies:
                attempts += 1
                continue

            return cookie

        return None

    def _mark_cookie_invalid(self, cookie: str) -> None:
        """Mark cookie as invalid and won't use it again."""
        self._invalid_cookies.add(cookie)

    def _check_robots(self, url: str) -> bool:
        """Check if URL is allowed by robots.txt.

        Returns True if allowed or respect_robots is False.
        """
        if not self.respect_robots:
            return True

        try:
            from urllib.parse import urlparse
            parsed = urlparse(url)
            base_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"

            rp = RobotFileParser()
            rp.set_url(base_url)
            rp.read()
            return rp.can_fetch("*", url)
        except Exception:
            # If we can't fetch robots.txt, default to allow
            return True

    async def _fetch_page(self, url: str) -> Optional[str]:
        """Fetch page content using StealthyFetcher.

        Uses proxy rotation and random delay.
        """
        # Check robots.txt first
        if not self._check_robots(url):
            print(f"[Robots] Disallowed: {url}")
            return None

        # Deduplication
        if self.enable_deduplication and url in self._seen_urls:
            print(f"[Dedupe] Already crawled: {url}")
            return None

        await self._random_delay()
        proxy = self._get_next_proxy()

        try:
            if self._fetcher is None:
                # Initialize StealthyFetcher
                fetcher_kwargs = {}
                if self.chrome_path:
                    fetcher_kwargs['browser_executable'] = self.chrome_path

                self._fetcher = StealthyFetcher(**fetcher_kwargs)

            if self.use_stealth:
                # Full stealth mode with browser
                response = await self._fetcher.async_fetch(
                    url,
                    proxy=proxy,
                    headless=True
                )
            else:
                # Lightweight fetch mode
                response = await asyncio.to_thread(
                    self._fetcher.fetch,
                    url,
                    proxy=proxy,
                    fetch_mode=FetchMode.FAST_MODE
                )

            if self.enable_deduplication:
                self._seen_urls.add(url)

            return response.text

        except Exception as e:
            print(f"[Fetch] Error fetching {url}: {str(e)}")
            if proxy:
                self._mark_proxy_failed(proxy)
            return None

    def _save_result(self, platform: str, keyword: str, data: Dict) -> None:
        """Save result to all configured output formats."""
        pass  # Will implement later

    # Platform crawlers - will add each in separate tasks
    async def crawl_wechat(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl WeChat public accounts."""
        raise NotImplementedError("WeChat crawling not implemented")

    async def crawl_xiaohongshu(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Xiaohongshu notes."""
        raise NotImplementedError("Xiaohongshu crawling not implemented")

    async def crawl_douyin(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Douyin videos."""
        raise NotImplementedError("Douyin crawling not implemented")

    async def crawl_kuaishou(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Kuaishou videos."""
        raise NotImplementedError("Kuaishou crawling not implemented")

    async def crawl_taobao(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Taobao products."""
        raise NotImplementedError("Taobao crawling not implemented")

    async def crawl_jd(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl JD products."""
        raise NotImplementedError("JD crawling not implemented")

    async def crawl_bilibili(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Bilibili videos."""
        raise NotImplementedError("Bilibili crawling not implemented")

    async def close(self) -> None:
        """Close browser and cleanup."""
        if self._fetcher:
            await self._fetcher.async_close()
        self._fetcher = None

    def run(self, crawler_method, *args, **kwargs) -> List[Dict]:
        """Synchronous wrapper to run async crawler.

        Usage: crawler.run(crawler.crawl_xiaohongshu, ["keyword"])
        """
        return asyncio.run(crawler_method(*args, **kwargs))
