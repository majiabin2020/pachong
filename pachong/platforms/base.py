"""Base platform crawler with shared two-level crawl pattern."""

from __future__ import annotations

import asyncio
import logging
import re
from abc import ABC, abstractmethod
from typing import Any, Callable, List, Dict, Optional

from bs4 import BeautifulSoup
from scrapling import StealthyFetcher

from pachong.fetcher import PageFetcher
from pachong.scroll import scroll_and_extract_ids
from pachong.output import OutputWriter
from pachong.cookie import CookiePool
from pachong.proxy import ProxyPool
from pachong.utils import fingerprint_manager, extract_html_content, select_text

logger = logging.getLogger("pachong.platform")


class BasePlatform(ABC):
    """Abstract base for platform crawlers.

    Implements the common two-level crawl pattern:
    - Level 1: keyword -> search URL -> fetch -> extract detail URLs
    - Level 2: concurrent detail fetch -> BeautifulSoup parse -> save

    Subclasses must implement:
    - name: platform identifier string
    - parse_detail(url, html) -> Dict: parse a detail page
    - build_search_url(keyword) -> str: build search URL

    Subclasses may override:
    - extract_ids_from_search(keyword, search_url) -> List[str]
    - max_concurrent: per-platform concurrency override
    """

    name: str = ""
    needs_cookie: bool = True
    max_concurrent: int = 10
    base_url: str = ""  # Platform base URL for resolving relative links
    search_domain: str = ""  # Domain for proxy cooldown (e.g. 'tieba.baidu.com')
    detail_url_template: str = (
        ""  # URL template with %s for item_id (e.g. 'https://example.com/video/%s')
    )

    # Regex patterns for extracting detail page IDs from search results
    id_patterns: List[re.Pattern] = []
    # CSS selectors for extracting detail URLs from HTML
    url_selectors: List[str] = []
    # URL pattern to match valid detail URLs (e.g. '/video/', '/note/')
    url_match_pattern: str = ""

    def __init__(
        self,
        fetcher: PageFetcher,
        output: OutputWriter,
        cookie_pool: CookiePool,
        proxy_pool: ProxyPool,
        config: Dict,
    ) -> None:
        self.fetcher = fetcher
        self.output = output
        self.cookie_pool = cookie_pool
        self.proxy_pool = proxy_pool
        self.config = config
        self.max_results = config.get("max_results_per_keyword", 200)
        self.debug = config.get("debug", False)
        self.chrome_path = config.get("chrome_path")
        self.use_stealth = config.get("use_stealth", True)
        self.max_scroll_passes = config.get("max_scroll_passes", 30)
        self.scroll_delay = config.get("scroll_delay", 3.0)
        self.scroll_target_count = config.get("scroll_target_count", 1000)
        self._seen_urls: set = set()
        self._results: List[Dict] = []

    def __repr__(self) -> str:
        return "%s(max_concurrent=%d)" % (type(self).__name__, self.max_concurrent)

    @property
    def _domain(self) -> str:
        """Domain for proxy cooldown. Prefers search_domain, falls back to name + '.com'."""
        return self.search_domain or (self.name + ".com")

    def build_search_url(self, keyword: str) -> str:
        """Build search URL for a keyword. Override for platform-specific URLs."""
        return ""

    def build_detail_url(self, item_id: str) -> str:
        """Build detail page URL from an extracted ID. Uses detail_url_template if set."""
        if self.detail_url_template:
            return self.detail_url_template % item_id
        return ""

    def _ids_to_urls(self, raw_ids: List[str]) -> List[str]:
        """Convert raw IDs to detail URLs, applying id_filter and dedup."""
        urls: List[str] = []
        for item_id in raw_ids:
            s = str(item_id)
            if s.startswith("http"):
                if s not in urls:
                    urls.append(s)
            elif self.id_filter(s):
                url = self.build_detail_url(s)
                if url and url not in urls:
                    urls.append(url)
            if len(urls) >= self.max_results:
                break
        return urls

    def id_filter(self, item_id: str) -> bool:
        """Validate an extracted ID. Return False to reject."""
        return True

    @abstractmethod
    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse a detail page into a result dict. Must be implemented by subclasses."""
        ...

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Extract detail page IDs/URLs from a search page.

        Default implementation: fetch page + scroll + regex extraction.
        Override for API-based or special extraction.

        Features enhanced error handling with multiple fallback strategies:
        1. Browser rendering with scroll
        2. Static fetch with DOM extraction
        3. Regex-based extraction from raw HTML
        """
        cookie = self.cookie_pool.get_next()
        proxy = self.proxy_pool.get_proxy(self._domain)
        ids: List[str] = []
        errors: List[str] = []

        # Strategy 1: Browser rendering with scroll
        if self.use_stealth:
            try:
                logger.info("[%s] Loading search page for: %s", self.name, keyword)
                _, ids = await self._browser_fetch_and_scroll(
                    search_url,
                    cookie=cookie,
                    proxy=proxy,
                    wait_for_timeout=60000,
                    timeout=180000,
                    id_filter=self.id_filter,
                )
                if ids:
                    logger.info(
                        "[%s] Browser rendering found %d IDs", self.name, len(ids)
                    )
            except Exception as e:
                error_msg = f"Browser rendering failed: {e}"
                logger.warning("[%s] %s", self.name, error_msg)
                errors.append(error_msg)

        # Strategy 2: Static fetch with DOM extraction
        if not ids:
            try:
                proxy = self.proxy_pool.get_proxy(self._domain)
                html = await self._static_fetch_html(
                    search_url, proxy=proxy, cookie=cookie
                )
                if html:
                    if self.url_selectors:
                        ids = self._extract_urls_from_html(
                            html, ", ".join(self.url_selectors)
                        )

                    # Try regex extraction if DOM extraction failed
                    if not ids and self.id_patterns:
                        ids = list(self._extract_ids_by_patterns(html, self.id_filter))
                        if ids:
                            logger.info(
                                "[%s] Regex extraction found %d IDs",
                                self.name,
                                len(ids),
                            )
            except Exception as e:
                error_msg = f"Static fetch failed: {e}"
                logger.info("[%s] %s", self.name, error_msg)
                errors.append(error_msg)

        # Log summary
        if ids:
            logger.info("[%s] Found %d items for: %s", self.name, len(ids), keyword)
        else:
            logger.warning(
                "[%s] No items found for: %s (errors: %s)",
                self.name,
                keyword,
                "; ".join(errors),
            )

        return ids[: self.max_results]

    def _resolve_url(self, href: str) -> str:
        """Resolve a potentially relative URL using base_url."""
        if not href:
            return ""
        # Skip non-HTTP schemes
        if any(
            href.startswith(s) for s in ("javascript:", "mailto:", "tel:", "data:", "#")
        ):
            return ""
        if href.startswith("//"):
            return "https:" + href
        if href.startswith("http"):
            return href
        if self.base_url:
            return (
                self.base_url + href
                if href.startswith("/")
                else self.base_url + "/" + href
            )
        return href

    @staticmethod
    def _extract_id_from_url(url: str, segment: str) -> Optional[str]:
        """Extract an ID from a URL path segment (e.g. '/video/123' -> '123')."""
        if segment in url:
            return url.split(segment)[-1].split("?")[0]
        return None

    @staticmethod
    def _parse_fields(soup: Any, fields: List[tuple]) -> Dict[str, str]:
        """Extract multiple text fields from soup using CSS selectors.

        Enhanced with fallback selectors and error handling.

        Args:
            soup: BeautifulSoup object
            fields: List of (field_name, css_selector) tuples
                   css_selector can be a string with comma-separated selectors
                   for fallback (e.g., '.title, h1, .main-title')

        Returns:
            Dict mapping field_name to extracted text (empty string if not found)
        """
        result = {}
        for name, selectors in fields:
            try:
                value = select_text(soup, selectors)
                result[name] = value
            except Exception as e:
                logger.debug("Error extracting field '%s': %s", name, e)
                result[name] = ""
        return result

    @staticmethod
    def _parse_fields_with_fallback(
        soup: Any,
        fields: List[tuple],
        fallback_selectors: Optional[Dict[str, List[str]]] = None,
    ) -> Dict[str, str]:
        """Extract fields with additional fallback selectors.

        Args:
            soup: BeautifulSoup object
            fields: List of (field_name, css_selector) tuples
            fallback_selectors: Optional dict mapping field_name to list of fallback selectors

        Returns:
            Dict mapping field_name to extracted text
        """
        result = {}
        fallback_selectors = fallback_selectors or {}

        for name, primary_selector in fields:
            value = ""

            # Try primary selector
            try:
                value = select_text(soup, primary_selector)
            except Exception as e:
                logger.debug("Primary selector failed for '%s': %s", name, e)

            # Try fallback selectors if primary failed
            if not value and name in fallback_selectors:
                for fallback in fallback_selectors[name]:
                    try:
                        value = select_text(soup, fallback)
                        if value:
                            break
                    except Exception:
                        continue

            result[name] = value

        return result

    async def _static_fetch_html(
        self, url: str, proxy: Optional[str] = None, cookie: Optional[str] = None
    ) -> Optional[str]:
        """Fetch page via static HTTP (no browser). Common fallback for all platforms."""
        return await self.fetcher.fetch_page(
            url,
            cookie=cookie,
            platform=self.name,
            proxy=proxy,
            seen_urls=self._seen_urls,
            enable_deduplication=False,
            on_cookie_invalid=self.cookie_pool.mark_invalid,
        )

    def _extract_urls_from_html(
        self,
        html: str,
        selectors: str,
        url_filter: Optional[Callable[[str], bool]] = None,
    ) -> List[str]:
        """Extract and resolve unique URLs from HTML using CSS selectors.

        Uses set for O(1) deduplication instead of list O(n) lookup.
        """
        soup = BeautifulSoup(html, "lxml")
        urls: List[str] = []
        seen: set = set()  # For O(1) deduplication

        for link in soup.select(selectors):
            href = link.get("href", "")
            url = self._resolve_url(href)
            if url and url not in seen:
                if url_filter is None or url_filter(url):
                    urls.append(url)
                    seen.add(url)
        return urls

    def _extract_ids_by_patterns(
        self,
        text: str,
        id_filter: Optional[Callable[[str], bool]] = None,
    ) -> set:
        """Extract IDs from text using all id_patterns. Returns set of matches."""
        found: set = set()
        for pattern in self.id_patterns:
            for match in pattern.findall(text):
                if id_filter is None or id_filter(match):
                    found.add(match)
        return found

    async def _extract_numeric_ids_fallback(
        self,
        full_response: Any,
        existing_ids: set,
        digit_pattern: re.Pattern,
        id_validator: Callable[[str], bool],
        min_count: int = 10,
    ) -> None:
        """Generic fallback: extract numeric IDs from rendered HTML when too few found.

        Modifies existing_ids in-place by adding valid numeric matches.
        """
        if len(existing_ids) >= min_count:
            return
        html = await self._get_page_content(full_response)
        if not html:
            return
        from pachong.utils import DUP_DIGIT_FILTER

        for match in digit_pattern.findall(html):
            if (
                not DUP_DIGIT_FILTER.match(match)
                and not match.startswith("00")
                and id_validator(match)
            ):
                existing_ids.add(match)

    async def _get_page_content(self, full_response: Any) -> str:
        """Extract HTML content from a StealthyFetcher response.

        Tries page.content() first, then falls back to html_content/text/content attributes.
        """
        page = getattr(full_response, "page", None)
        if page:
            try:
                html = await page.content()
                if html and len(html) > 100:
                    return html
            except Exception as e:
                logger.debug("[%s] page.content() failed: %s", self.name, e)

        return await extract_html_content(full_response)

    async def _browser_fetch(
        self,
        url: str,
        cookie: Optional[str] = None,
        proxy: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        wait_for_timeout: int = 30000,
        timeout: int = 60000,
    ) -> str:
        """Simple browser fetch without scroll. Returns HTML content string."""
        if headers is None:
            headers = fingerprint_manager.get_headers(platform=self.name, cookie=cookie)

        full_response = await StealthyFetcher.async_fetch(
            url,
            headless=True,
            headers=headers,
            wait_for_timeout=wait_for_timeout,
            timeout=timeout,
            executable_path=self.chrome_path,
        )
        return await self._get_page_content(full_response)

    async def _browser_fetch_and_scroll(
        self,
        url: str,
        cookie: Optional[str] = None,
        proxy: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        wait_for_selector: Optional[str] = None,
        wait_for_timeout: int = 60000,
        scroll_delay: int = 3000,
        timeout: int = 180000,
        capture_xhr: Optional[str] = None,
        **scroll_kwargs: Any,
    ) -> tuple:
        """Common browser fetch + scroll-and-extract-ids pattern.

        Returns (full_response, raw_ids) tuple.
        Platforms can pass scroll_kwargs to override scroll_and_extract_ids params.
        """
        if headers is None:
            headers = fingerprint_manager.get_headers(platform=self.name, cookie=cookie)

        fetch_kwargs: Dict[str, Any] = {
            "url": url,
            "proxy": proxy,
            "headless": True,
            "headers": headers,
            "wait_for_timeout": wait_for_timeout,
            "scroll_to_bottom": True,
            "scroll_delay": scroll_delay,
            "timeout": timeout,
            "executable_path": self.chrome_path,
        }
        if wait_for_selector:
            fetch_kwargs["wait_for_selector"] = wait_for_selector
        if capture_xhr:
            fetch_kwargs["capture_xhr"] = capture_xhr

        full_response = await StealthyFetcher.async_fetch(**fetch_kwargs)

        scroll_defaults = {
            "platform_label": self.name,
            "max_scroll_passes": self.max_scroll_passes,
            "scroll_delay": scroll_delay,
            "target_count": self.scroll_target_count,
            "debug": self.debug,
        }
        scroll_defaults.update(scroll_kwargs)

        raw_ids: List[str] = []
        if self.id_patterns:
            raw_ids = await scroll_and_extract_ids(
                full_response,
                self.id_patterns,
                **scroll_defaults,
            )

        return full_response, raw_ids

    async def _fetch_details_concurrent(
        self,
        urls: List[str],
        max_concurrent: Optional[int] = None,
        timeout_per_task: int = 60,
    ) -> List[Dict]:
        """Fetch and parse multiple detail pages concurrently.

        Args:
            urls: List of URLs to fetch
            max_concurrent: Maximum concurrent tasks (default: self.max_concurrent)
            timeout_per_task: Timeout in seconds for each task (default: 60)
        """
        concurrency = max_concurrent or self.max_concurrent
        semaphore = asyncio.Semaphore(concurrency)
        results = []

        async def _fetch_one(url: str) -> Optional[Dict]:
            """Fetch and parse a single detail page within semaphore with timeout."""
            async with semaphore:
                try:
                    cookie = self.cookie_pool.get_next()
                    proxy = self.proxy_pool.get_proxy(self._domain)

                    # Apply per-task timeout
                    html = await asyncio.wait_for(
                        self.fetcher.fetch_page(
                            url,
                            cookie=cookie,
                            platform=self.name,
                            proxy=proxy,
                            seen_urls=self._seen_urls,
                            on_cookie_invalid=self.cookie_pool.mark_invalid,
                        ),
                        timeout=timeout_per_task,
                    )

                    if not html:
                        return None

                    return self.parse_detail(url, html)

                except asyncio.TimeoutError:
                    logger.warning(
                        "[%s] Timeout fetching %s (%ds)",
                        self.name,
                        url,
                        timeout_per_task,
                    )
                    return None
                except Exception as e:
                    logger.error("[%s] Error parsing %s: %s", self.name, url, e)
                    return None

        tasks = [_fetch_one(url) for url in urls]
        parsed = await asyncio.gather(*tasks, return_exceptions=True)

        for result in parsed:
            if isinstance(result, Exception):
                logger.error("[%s] Task exception: %s", self.name, result)
            elif result:
                results.append(result)

        return results

    async def _process_keyword(self, item: str) -> List[Dict]:
        """Process a single keyword or URL. Returns parsed results."""
        if item.startswith("http"):
            detail_urls = [item]
        else:
            search_url = self.build_search_url(item)
            if not search_url:
                logger.warning("[%s] No search URL for keyword: %s", self.name, item)
                return []
            detail_urls = await self.extract_ids_from_search(item, search_url)
            if not detail_urls:
                logger.info("[%s] No results found for: %s", self.name, item)
                return []
            logger.info(
                "[%s] Found %d items for: %s", self.name, len(detail_urls), item
            )

        parsed = await self._fetch_details_concurrent(detail_urls[: self.max_results])
        for result in parsed:
            result["keyword"] = item  # Override: parse_detail doesn't know the keyword
            self.output.save_result(self.name, item, result)
        logger.info("[%s] Crawled %d results for: %s", self.name, len(parsed), item)
        return parsed

    async def crawl(self, keywords_or_urls: List[str]) -> List[Dict]:
        """Main crawl entry point. Orchestrates Level 1 + Level 2.

        Args:
            keywords_or_urls: List of keywords to search or direct URLs

        Returns:
            List of parsed result dicts
        """
        keyword_concurrency = self.config.get("keyword_concurrency", 1)
        results = await self._run_with_concurrency(
            keywords_or_urls, keyword_concurrency
        )
        self._results.extend(results)
        return results

    async def _run_with_concurrency(
        self, items: List[str], concurrency: int
    ) -> List[Dict]:
        """Dispatch keywords with optional concurrency."""
        if concurrency <= 1 or len(items) <= 1:
            return [r for item in items for r in await self._process_keyword(item)]

        sem = asyncio.Semaphore(concurrency)

        async def _guarded(item: str) -> List[Dict]:
            """Process a single keyword within concurrency semaphore."""
            async with sem:
                return await self._process_keyword(item)

        all_results = await asyncio.gather(*[_guarded(i) for i in items])
        return [r for batch in all_results if isinstance(batch, list) for r in batch]
