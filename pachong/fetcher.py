"""Unified page fetcher with StealthyFetcher + requests.Session pooling.

Optimized for anti-detection:
- Enhanced browser fingerprint
- Random mouse movements and scrolling
- Realistic request headers
- Smart delay strategies
- HTTP status code handling (429 backoff)
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Optional, Dict, Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from scrapling import StealthyFetcher

from pachong.config import DEFAULT_MAX_RETRIES, DOMAIN_DELAYS
from pachong.utils import fingerprint_manager, get_domain, extract_html_content

logger = logging.getLogger("pachong.fetcher")

# Login detection keywords (frozenset for O(1) lookup)
LOGIN_KEYWORDS = frozenset(["需要登录", "请登录", "扫码登录", "登录后查看"])

# CAPTCHA detection keywords (frozenset for O(1) lookup)
CAPTCHA_KEYWORDS = frozenset(["验证码", "captcha", "CAPTCHA", "滑块验证", "请完成验证", "安全验证"])

# HTTP status codes that indicate rate limiting or temporary issues
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
RATE_LIMIT_STATUS_CODES = {429}

# Anti-detection: Realistic browser behavior patterns
MOUSE_MOVE_PATTERNS = [
    "await page.mouse.move({x}, {y});",
    "await page.mouse.move({x2}, {y2}, {{steps: 5}});",
]

SCROLL_PATTERNS = [
    "window.scrollBy(0, {distance});",
    "window.scrollTo(0, {position});",
    "document.documentElement.scrollTop = {position};",
]


class PageFetcher:
    """Unified page fetcher with connection pooling, retry, and rate limiting.

    Features:
    - requests.Session with HTTPAdapter for TCP connection reuse
    - StealthyFetcher for anti-crawl platforms with enhanced stealth
    - Per-domain rate limiting
    - Exponential backoff retry
    - Automatic login detection and cookie invalidation
    - Async robots.txt checking
    - HTTP 429 rate limit handling
    - Random mouse movements and scrolling for anti-detection
    """

    def __init__(
        self,
        *,
        use_stealth: bool = True,
        max_retries: int = DEFAULT_MAX_RETRIES,
        respect_robots: bool = True,
        chrome_path: Optional[str] = None,
        min_delay: float = 5.0,
        max_delay: float = 15.0,
        min_content_length: int = 100,
        connect_timeout: float = 10.0,
        read_timeout: float = 60.0,
    ) -> None:
        self.use_stealth = use_stealth
        self.max_retries = max_retries
        self.respect_robots = respect_robots
        self.chrome_path = chrome_path
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.min_content_length = min_content_length
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout

        # Connection-pooled session for non-stealth requests
        self._session = requests.Session()
        retry_strategy = Retry(
            total=2, backoff_factor=1, status_forcelist=[500, 502, 503, 504]
        )
        adapter = HTTPAdapter(
            pool_connections=10, pool_maxsize=20, max_retries=retry_strategy
        )
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

        # Per-domain last request time for rate limiting
        self._last_request_time: Dict[str, float] = {}
        # Cached robots.txt results: domain -> (is_valid, can_fetch)
        self._robots_cache: Dict[str, tuple] = {}
        # Cached domain delays: domain -> delay
        self._domain_delay_cache: Dict[str, float] = {}
        # Rate limit backoff times: domain -> timestamp when backoff ends
        self._rate_limit_backoff: Dict[str, float] = {}
        # Per-domain rate limit count for exponential backoff
        self._rate_limit_count: Dict[str, int] = {}

    def _get_domain_delay(self, domain: str) -> float:
        """Get domain-specific minimum delay, with caching."""
        if domain in self._domain_delay_cache:
            return self._domain_delay_cache[domain]
        for d, delay in DOMAIN_DELAYS.items():
            if d in domain:
                self._domain_delay_cache[domain] = delay
                return delay
        return 0.0

    async def random_delay(self, domain: str = "") -> None:
        """Smart delay: uses domain-specific minimum if available, otherwise config range."""
        # Check for rate limit backoff
        if domain and domain in self._rate_limit_backoff:
            backoff_until = self._rate_limit_backoff[domain]
            if time.time() < backoff_until:
                wait_time = backoff_until - time.time()
                logger.info("[RateLimit] Backing off %s for %.1fs", domain, wait_time)
                await asyncio.sleep(wait_time)
                return

        min_d = self.min_delay
        if domain:
            min_d = max(min_d, self._get_domain_delay(domain))

        delay = random.uniform(min_d, max(self.max_delay, min_d + 2))

        # Enforce per-domain minimum interval
        if domain and domain in self._last_request_time:
            elapsed = time.time() - self._last_request_time[domain]
            if elapsed < delay:
                await asyncio.sleep(delay - elapsed)

        # Random jitter to appear more human-like
        jitter = random.uniform(0.5, 2.0)
        await asyncio.sleep(jitter)

        if domain:
            self._last_request_time[domain] = time.time()

    async def _check_robots_async(self, url: str) -> bool:
        """Async check if URL is allowed by robots.txt. Results cached per domain."""
        if not self.respect_robots:
            return True

        try:
            parsed = urlparse(url)
            domain = parsed.netloc

            if domain in self._robots_cache:
                is_valid, can_fetch = self._robots_cache[domain]
                if is_valid:
                    return can_fetch
                # If previously failed to fetch robots, allow access
                return True

            # Fetch robots.txt asynchronously
            base_url = "%s://%s/robots.txt" % (parsed.scheme, domain)

            try:
                # Use asyncio.to_thread to avoid blocking
                def _fetch_robots():
                    rp = RobotFileParser()
                    rp.set_url(base_url)
                    rp.read()
                    return rp.can_fetch("*", url)

                can_fetch = await asyncio.to_thread(_fetch_robots)
                self._robots_cache[domain] = (True, can_fetch)
                return can_fetch

            except Exception as e:
                logger.debug("[Robots] Failed to fetch %s: %s", base_url, e)
                # Cache the failure and allow access
                self._robots_cache[domain] = (False, True)
                return True

        except Exception:
            return True

    def _handle_rate_limit(self, domain: str, status_code: int) -> None:
        """Handle rate limit response by setting backoff."""
        if status_code == 429:
            # Exponential backoff: 60 seconds for first rate limit, doubling each time
            current_backoff = self._rate_limit_count.get(domain, 0)
            self._rate_limit_count[domain] = current_backoff + 1

            backoff_duration = min(60 * (2**current_backoff), 3600)  # Max 1 hour
            self._rate_limit_backoff[domain] = time.time() + backoff_duration
            logger.warning(
                "[RateLimit] HTTP 429 for %s, backing off for %ds",
                domain,
                backoff_duration,
            )

    async def _simulate_human_behavior(self, page: Any) -> None:
        """Simulate human-like behavior on the page."""
        try:
            # Random mouse movements
            for _ in range(random.randint(2, 5)):
                x = random.randint(100, 800)
                y = random.randint(100, 600)
                await page.mouse.move(x, y)
                await asyncio.sleep(random.uniform(0.1, 0.3))

            # Random scrolling
            scroll_distance = random.randint(100, 500)
            await page.evaluate(f"window.scrollBy(0, {scroll_distance})")
            await asyncio.sleep(random.uniform(0.2, 0.5))

            # Sometimes scroll back up
            if random.random() < 0.3:
                await page.evaluate(f"window.scrollBy(0, -{scroll_distance // 2})")
                await asyncio.sleep(random.uniform(0.1, 0.3))

        except Exception as e:
            logger.debug("[AntiDetect] Behavior simulation failed: %s", e)

    async def _fetch_once(
        self,
        url: str,
        headers: Dict[str, str],
        proxy: Optional[str] = None,
    ) -> Any:
        """Single fetch attempt via stealth or plain HTTP."""
        if self.use_stealth:
            # Enhanced StealthyFetcher options for better anti-detection
            return await StealthyFetcher.async_fetch(
                url,
                proxy=proxy,
                headless=True,
                wait_for_selector="#app, .search-container, .feed-container, body",
                timeout=30000,
                headers=headers,
                executable_path=self.chrome_path,
                # Anti-detection options
                human_like=True,
                disable_resources=False,
                network_idle=True,
            )
        proxy_dict = {"http": proxy, "https": proxy} if proxy else None
        return self._session.get(url, headers=headers, proxies=proxy_dict, timeout=(self.connect_timeout, self.read_timeout))

    def _validate_content(
        self,
        content: str,
        cookie: Optional[str],
        url: str,
        on_cookie_invalid: Optional[Callable] = None,
    ) -> bool:
        """Check content for login walls and minimum length. Returns False if invalid."""
        if cookie and any(kw in content for kw in LOGIN_KEYWORDS):
            logger.warning("[Cookie] Login required for %s, marking invalid", url)
            if on_cookie_invalid:
                on_cookie_invalid(cookie)
            return False
        if any(kw in content for kw in CAPTCHA_KEYWORDS):
            logger.warning("[CAPTCHA] Verification required for %s, skipping", url)
            return False
        if not content or len(content.strip()) < self.min_content_length:
            logger.debug(
                "[Fetch] %s: content too short (%d < %d)",
                url,
                len(content),
                self.min_content_length,
            )
            return False
        return True

    async def fetch_page(
        self,
        url: str,
        cookie: Optional[str] = None,
        platform: str = "",
        proxy: Optional[str] = None,
        seen_urls: Optional[set] = None,
        enable_deduplication: bool = True,
        on_cookie_invalid: Optional[Callable] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Optional[str]:
        """Fetch page content with retry, UA rotation, proxy support, and rate limiting.

        Args:
            url: URL to fetch
            cookie: Optional cookie string
            platform: Platform name for header fingerprinting
            proxy: Optional proxy URL
            seen_urls: Set of already-crawled URLs for dedup
            enable_deduplication: Whether to skip already-seen URLs
            on_cookie_invalid: Callback when cookie is detected as invalid
            extra_headers: Additional headers to merge

        Returns:
            Page HTML content or None on failure
        """
        if not await self._check_robots_async(url):
            logger.info("[Robots] Disallowed: %s", url)
            return None

        if enable_deduplication and seen_urls and url in seen_urls:
            logger.debug("[Dedupe] Already crawled: %s", url)
            return None

        domain = get_domain(url)
        await self.random_delay(domain)

        headers = fingerprint_manager.get_headers(platform=platform, cookie=cookie)
        if extra_headers:
            headers.update(extra_headers)

        content = await self._fetch_with_retry(url, headers, proxy, domain)
        if content is None:
            return None

        if not self._validate_content(content, cookie, url, on_cookie_invalid):
            return None

        if enable_deduplication and seen_urls is not None:
            seen_urls.add(url)
        return content

    async def _fetch_with_retry(
        self,
        url: str,
        headers: Dict[str, str],
        proxy: Optional[str],
        domain: str = "",
    ) -> Optional[str]:
        """Fetch with retry and exponential backoff. Returns content or None.

        Handles HTTP status codes:
        - 429: Rate limit with exponential backoff
        - 500/502/503/504: Server errors with retry
        - Other non-200: Fail immediately
        """
        last_exception = None
        for attempt in range(1, self.max_retries + 1):
            try:
                response = await self._fetch_once(url, headers, proxy)

                # Check HTTP status code for plain requests
                if not self.use_stealth:
                    status_code = getattr(response, "status_code", None)

                    if status_code is not None:
                        if status_code in RATE_LIMIT_STATUS_CODES:
                            self._handle_rate_limit(domain, status_code)
                            # Wait for rate limit backoff
                            if domain in self._rate_limit_backoff:
                                wait_time = (
                                    self._rate_limit_backoff[domain] - time.time()
                                )
                                if wait_time > 0:
                                    await asyncio.sleep(wait_time)
                            continue

                        if status_code in RETRY_STATUS_CODES:
                            logger.warning(
                                "[Fetch] HTTP %d for %s, attempt %d/%d",
                                status_code,
                                url,
                                attempt,
                                self.max_retries,
                            )
                            if attempt < self.max_retries:
                                wait = min(2**attempt, 30)
                                await asyncio.sleep(wait)
                                continue

                        # For other non-200 status codes, return None
                        if status_code != 200:
                            logger.warning("[Fetch] HTTP %d for %s", status_code, url)
                            return None

                return await extract_html_content(response, min_length=0)

            except Exception as e:
                last_exception = e
                logger.warning(
                    "[Fetch] Attempt %d/%d failed for %s: %s",
                    attempt,
                    self.max_retries,
                    url,
                    e,
                )
                if attempt < self.max_retries:
                    wait = min(2**attempt, 30)
                    logger.info("[Fetch] Retrying in %ds...", wait)
                    await asyncio.sleep(wait)

        logger.error(
            "[Fetch] All %d attempts failed for %s: %s",
            self.max_retries,
            url,
            last_exception,
        )
        return None

    async def close(self) -> None:
        """Close the underlying session."""
        self._session.close()
