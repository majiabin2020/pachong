import asyncio
import logging
import random
import time
import json
import os
import re
import sqlite3
from datetime import datetime
from typing import List, Dict, Optional, Union, Callable, Set
from urllib.robotparser import RobotFileParser
from urllib.parse import quote, urlparse

import openpyxl
import requests
from bs4 import BeautifulSoup
from scrapling import StealthyFetcher
from playwright.async_api import Browser, async_playwright

# Default configuration
DEFAULT_MIN_DELAY = 5
DEFAULT_MAX_DELAY = 15
DEFAULT_OUTPUT_DIR = "./output"

# User-Agent rotation pool
USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15',
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1',
    'Mozilla/5.0 (Linux; Android 10; SM-G973F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36',
]

# Configure module-level logger
logger = logging.getLogger('pachong')
logger.addHandler(logging.NullHandler())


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
        self.max_results_per_keyword = self.config.get('max_results_per_keyword', 200)
        self.max_retries = self.config.get('max_retries', 3)
        self.ua_rotation = self.config.get('ua_rotation', True)

        # Scroll behaviour
        self.max_scroll_passes = self.config.get('max_scroll_passes', 30)
        self.scroll_delay = self.config.get('scroll_delay', 3.0)
        self.scroll_target_count = self.config.get('scroll_target_count', 1000)

        # Debug
        self.debug = self.config.get('debug', False)

        # Concurrency
        self.max_concurrent = self.config.get('max_concurrent', 5)

        # Setup logging
        log_level = self.config.get('log_level', 'INFO')
        self._setup_logging(log_level)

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
        self._seen_urls: Set[str] = set()
        self._results: List[Dict] = []

        # Initialize
        self._setup_output_dir()
        self._load_seen_urls()

    def _setup_output_dir(self) -> None:
        """Create output directory if it doesn't exist."""
        if not os.path.exists(self.output_dir):
            os.makedirs(self.output_dir)

    def _setup_logging(self, log_level: str) -> None:
        """Configure logging level and format."""
        level = getattr(logging, log_level.upper(), logging.INFO)
        logger.setLevel(level)
        if not logger.handlers or all(isinstance(h, logging.NullHandler) for h in logger.handlers):
            handler = logging.StreamHandler()
            formatter = logging.Formatter(
                '%(asctime)s [%(levelname)s] %(message)s',
                datefmt='%H:%M:%S'
            )
            handler.setFormatter(formatter)
            logger.handlers = [handler]

    def _get_random_ua(self) -> str:
        """Return a random User-Agent string."""
        return random.choice(USER_AGENTS)

    def _load_seen_urls(self) -> None:
        """Load already crawled URLs from SQLite for deduplication."""
        if not self.enable_deduplication or 'sqlite' not in self.output_formats:
            return

        db_path = os.path.join(self.output_dir, 'crawler.db')
        if not os.path.exists(db_path):
            return

        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            # Get all tables that exist
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = cursor.fetchall()

            for (table_name,) in tables:
                try:
                    cursor.execute(f"SELECT url FROM {table_name} WHERE url IS NOT NULL")
                    for (url,) in cursor.fetchall():
                        self._seen_urls.add(url)
                except sqlite3.OperationalError:
                    pass  # Table doesn't have url column, skip

            conn.close()
        except Exception as e:
            pass  # Ignore errors loading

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
            except Exception as e:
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
            parsed = urlparse(url)
            base_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"

            rp = RobotFileParser()
            rp.set_url(base_url)
            rp.read()
            return rp.can_fetch("*", url)
        except Exception as e:
            # If we can't fetch robots.txt, default to allow
            return True

    def _extract_content(self, response) -> str:
        """Extract text content from various response types."""
        content = ""
        if hasattr(response, 'html_content') and response.html_content:
            content = response.html_content
        elif hasattr(response, 'text') and response.text:
            content = response.text
        elif hasattr(response, 'text'):
            content = response.text
            if not content.strip() and hasattr(response, 'content'):
                content = response.content.decode('utf-8', errors='ignore')
        elif hasattr(response, 'content'):
            content = response.content.decode('utf-8', errors='ignore')
        elif callable(getattr(response, 'text', None)):
            try:
                content = asyncio.run(response.text())
            except Exception:
                pass
        return content

    async def _fetch_page(self, url: str, cookie: Optional[str] = None) -> Optional[str]:
        """Fetch page content with retry, UA rotation, and proxy support.

        Uses exponential backoff retry on transient failures.
        Returns None if login is detected (cookie invalid) or all retries exhausted.
        """
        if not self._check_robots(url):
            logger.info("[Robots] Disallowed: %s", url)
            return None

        if self.enable_deduplication and url in self._seen_urls:
            logger.debug("[Dedupe] Already crawled: %s", url)
            return None

        await self._random_delay()
        proxy = self._get_next_proxy()

        last_exception = None
        for attempt in range(1, self.max_retries + 1):
            try:
                headers = {}
                if self.ua_rotation:
                    headers['User-Agent'] = self._get_random_ua()
                if cookie:
                    headers['Cookie'] = cookie

                if self.use_stealth:
                    response = await StealthyFetcher.async_fetch(
                        url,
                        proxy=proxy,
                        headless=True,
                        wait_for_selector='#app, .search-container, .feed-container',
                        timeout=30000,
                        headers=headers if headers else None,
                        executable_path=self.chrome_path,
                    )
                else:
                    proxy_dict = None
                    if proxy:
                        proxy_dict = {'http': proxy, 'https': proxy}
                    response = requests.get(url, headers=headers, proxies=proxy_dict, timeout=30)

                content = self._extract_content(response)

                login_keywords = ["需要登录", "请登录", "扫码登录", "登录后查看"]
                logger.debug("[Fetch] %s: content length=%d", url, len(content))
                if cookie and any(kw in content for kw in login_keywords):
                    logger.warning("[Cookie] Login required for %s, marking invalid", url)
                    self._mark_cookie_invalid(cookie)

                if not content or len(content.strip()) < 100:
                    logger.debug("[Fetch] %s: content too short", url)
                    return None

                if self.enable_deduplication:
                    self._seen_urls.add(url)

                return content

            except Exception as e:
                last_exception = e
                logger.warning("[Fetch] Attempt %d/%d failed for %s: %s", attempt, self.max_retries, url, e)
                if proxy:
                    self._mark_proxy_failed(proxy)
                    proxy = self._get_next_proxy()
                if attempt < self.max_retries:
                    wait = min(2 ** attempt, 30)
                    logger.info("[Fetch] Retrying in %ds...", wait)
                    await asyncio.sleep(wait)

        logger.error("[Fetch] All %d attempts failed for %s: %s", self.max_retries, url, last_exception)
        return None

    def _save_result(self, platform: str, keyword: str, data: Dict) -> None:
        """Save single result to all configured output formats."""
        platform_dir = os.path.join(self.output_dir, platform)

        if not os.path.exists(platform_dir):
            os.makedirs(platform_dir)

        # Add metadata
        data['_crawled_at'] = datetime.now().isoformat()
        data['_keyword'] = keyword

        self._results.append(data)

        # Save to each format
        if 'excel' in self.output_formats:
            self._save_to_excel(platform_dir, platform, keyword, data)

        if 'jsonl' in self.output_formats:
            self._save_to_jsonl(platform_dir, platform, keyword, data)

        if 'sqlite' in self.output_formats:
            self._save_to_sqlite(platform, data)

    def _save_to_excel(self, platform_dir: str, platform: str, keyword: str, data: Dict) -> None:
        """Save result to Excel file. Creates file if doesn't exist."""
        filename = f"{platform}_{keyword}.xlsx"
        filepath = os.path.join(platform_dir, filename)

        # If file doesn't exist, create with headers and first row
        if not os.path.exists(filepath):
            wb = openpyxl.Workbook()
            ws = wb.active
            # Write headers from dict keys
            headers = list(data.keys())
            for col_idx, header in enumerate(headers, 1):
                ws.cell(row=1, column=col_idx, value=header)
            # Write first row
            for col_idx, key in enumerate(headers, 1):
                value = data[key]
                if isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False)
                ws.cell(row=2, column=col_idx, value=value)
            wb.save(filepath)
            return

        # File exists: read headers from row 1 and use that order
        wb = openpyxl.load_workbook(filepath)
        ws = wb.active
        next_row = ws.max_row + 1

        # Read headers from existing file
        headers = []
        for col in range(1, ws.max_column + 1):
            header = ws.cell(row=1, column=col).value
            if header is not None:
                headers.append(header)

        # Write row using header order
        for col_idx, key in enumerate(headers, 1):
            value = data.get(key, '')
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            ws.cell(row=next_row, column=col_idx, value=value)

        wb.save(filepath)

    def _save_to_jsonl(self, platform_dir: str, platform: str, keyword: str, data: Dict) -> None:
        """Append result to JSONL file."""
        filename = f"{platform}_{keyword}.jsonl"
        filepath = os.path.join(platform_dir, filename)

        with open(filepath, 'a', encoding='utf-8') as f:
            f.write(json.dumps(data, ensure_ascii=False) + '\n')

    def _save_to_sqlite(self, platform: str, data: Dict) -> None:
        """Save result to SQLite database. Creates table if doesn't exist."""
        db_path = os.path.join(self.output_dir, 'crawler.db')
        # Sanitize table name to prevent SQL injection
        table_name = re.sub(r'[^a-zA-Z0-9_]', '_', platform)

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Create table if not exists - use simple schema with id and data
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {table_name} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE,
                data TEXT,
                crawled_at TEXT
            )
        """)

        # Get URL from data if present
        url = data.get('url', None)

        # Check for duplicate if URL exists
        if url and self.enable_deduplication:
            cursor.execute(f"SELECT id FROM {table_name} WHERE url = ?", (url,))
            if cursor.fetchone():
                conn.close()
                return  # Already exists, skip

        # Insert
        cursor.execute(f"""
            INSERT INTO {table_name} (url, data, crawled_at)
            VALUES (?, ?, ?)
        """, (
            url,
            json.dumps(data, ensure_ascii=False),
            data['_crawled_at']
        ))

        conn.commit()
        conn.close()

    def _parse_wechat_article(self, soup: BeautifulSoup, url: str) -> Optional[Dict]:
        """Parse a WeChat article from BeautifulSoup object."""
        rich_media = soup.select_one('.rich_media')
        if not rich_media:
            return None

        try:
            title_elem = rich_media.select_one('.rich_media_title')
            title = title_elem.get_text(strip=True) if title_elem else ''

            author_elem = rich_media.select_one('.rich_media_meta_text')
            author = author_elem.get_text(strip=True) if author_elem else ''

            date_elem = rich_media.select_one('#post-date')
            publish_date = date_elem.get_text(strip=True) if date_elem else ''

            content_elem = rich_media.select_one('.rich_media_content')
            if content_elem:
                full_content = content_elem.get_text(strip=True)
                content = full_content[:500] + '...' if len(full_content) > 500 else full_content
            else:
                content = ''

            return {
                'title': title,
                'url': url,
                'author': author,
                'publish_date': publish_date,
                'content_preview': content,
                'keyword': url,
                'platform': 'wechat',
            }
        except Exception as e:
            logger.info(f"[WeChat] Error parsing article: {e}")
            return None

    # Platform crawlers - will add each in separate tasks
    async def crawl_wechat(self, urls: List[str]) -> List[Dict]:
        """Crawl WeChat public account articles.

        Requires authenticated cookie from mp.weixin.qq.com.
        Two-level crawling:
        - Level 1: Parse input URLs to collect article links (from collection pages)
                   or direct results (from single article pages)
        - Level 2: Fetch article detail pages concurrently for full content
        """
        results = []
        article_urls = []  # URLs to fetch concurrently in level 2

        # Level 1: Parse input URLs
        for url in urls:
            cookie = self._get_next_cookie()
            html = await self._fetch_page(url, cookie=cookie)
            if not html:
                continue

            try:
                soup = BeautifulSoup(html, 'lxml')

                # Case 1: Collection page - collect article URLs for concurrent fetching
                collection_articles = soup.select('.weui_media_box')
                if collection_articles:
                    for article in collection_articles:
                        try:
                            link_elem = article.select_one('a[href*="mp.weixin.qq.com/s/"]')
                            if not link_elem:
                                continue
                            link = link_elem.get('href')
                            if link and not link.startswith('http'):
                                link = 'https://mp.weixin.qq.com' + link
                            article_urls.append(link)
                        except Exception as e:
                            logger.info(f"[WeChat] Error parsing collection article: {e}")

                # Case 2: Direct article page - parse immediately
                else:
                    result = self._parse_wechat_article(soup, url)
                    if result:
                        self._save_result('wechat', url, result)
                        results.append(result)
            except Exception as e:
                logger.info(f"[WeChat] Error parsing page: {e}")

        logger.info(f"[WeChat] Collected {len(article_urls)} article URLs for concurrent fetching")

        # Level 2: Fetch article detail pages concurrently
        if article_urls:
            previous_length = len(results)

            async def _parse_wechat_article_page(article_url: str, html: str) -> Optional[Dict]:
                soup = BeautifulSoup(html, 'lxml')
                return self._parse_wechat_article(soup, article_url)

            parsed = await self._fetch_details_concurrent(
                article_urls, _parse_wechat_article_page, max_concurrent=self.max_concurrent
            )
            for result in parsed:
                if result:
                    self._save_result('wechat', result['url'], result)
                    results.append(result)

            logger.info(f"[WeChat] Crawled {len(results) - previous_length} detail articles concurrently")

        logger.info(f"[WeChat] Total crawled: {len(results)} results")
        return results

    async def crawl_xiaohongshu(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Xiaohongshu (Little Red Book) notes.

        Requires cookie for full access.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct note URL - crawl as single note
                note_urls = [keyword_or_url]
            else:
                # Search by keyword - Xiaohongshu requires full JavaScript rendering
                # Use StealthyFetcher (headless browser) to get fully rendered HTML
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                # Original search endpoint
                url = f"https://www.xiaohongshu.com/search_result?keyword={encoded_keyword}&type=51"

                await self._random_delay()

                note_urls = []

                # First try direct API request (more reliable than page scraping)
                # Try multiple public API endpoints
                api_endpoints = [
                    f"https://www.xiaohongshu.com/api/sns/v1/search/notes_by_keyword?keyword={encoded_keyword}&page=1&page_size=50&sort=general",
                    f"https://www.xiaohongshu.com/api/sns/web/v1/search/notes?keyword={encoded_keyword}&page=1&page_size=50",
                ]

                for api_url in api_endpoints:
                    try:
                        proxy = self._get_next_proxy()
                        headers = {
                            'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1',
                            'Accept': 'application/json, text/plain, */*',
                            'Origin': 'https://www.xiaohongshu.com',
                            'Referer': url,
                        }
                        logger.info(f"[Xiaohongshu] Trying direct API: {api_url}")
                        # Use requests library for direct API call
                        proxy_dict = None
                        if proxy:
                            proxy_dict = {
                                'http': proxy,
                                'https': proxy,
                            }
                        resp = requests.get(api_url, headers=headers, proxies=proxy_dict, timeout=30)
                        logger.info(f"[Xiaohongshu] API {api_url} returned status {resp.status_code}")
                        if resp.status_code == 200:
                            try:
                                data = resp.json()
                                logger.info(f"[Xiaohongshu] API response keys: {list(data.keys())[:10]}")
                                items = []
                                if 'data' in data and 'notes' in data['data']:
                                    items = data['data']['notes']
                                elif 'data' in data and 'items' in data['data']:
                                    items = data['data']['items']
                                elif 'data' in data and isinstance(data['data'], list):
                                    items = data['data']
                                elif 'items' in data:
                                    items = data['items']
                                logger.info(f"[Xiaohongshu] Found {len(items)} items in API response")
                                for item in items:
                                    if isinstance(item, str):
                                        # item is already the note id
                                        note_id = item
                                    else:
                                        note_id = (
                                            item.get('note_id') or
                                            item.get('noteId') or
                                            item.get('id')
                                        )
                                    if note_id:
                                        note_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}"
                                        if note_url not in note_urls:
                                            note_urls.append(note_url)
                                if len(note_urls) > 0:
                                    logger.info(f"[Xiaohongshu] Got {len(note_urls)} notes from API")
                                    break
                            except Exception as e:
                                logger.error(f"[Xiaohongshu] JSON parse failed: {e}")
                    except Exception as e:
                        logger.error(f"[Xiaohongshu] API failed: {e}")
                        continue

                # If API didn't work, fall back to headless browser scraping
                if not note_urls and self.use_stealth:
                    # Use Scrapling directly to get the full response object
                    try:
                        proxy = self._get_next_proxy()
                        logger.info(f"[Xiaohongshu] Loading page and capturing XHR (this may take a while)...")
                        # Use mobile User-Agent to bypass detection
                        headers = {
                            'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1'
                        }
                        full_response = await StealthyFetcher.async_fetch(
                            url,
                            proxy=proxy,
                            headless=True,
                            headers=headers,
                            wait_for_selector='#app .search-list, #app .feed-container, .search-result, .feed-container, .note-item, .search-items, #app > div, .feed',
                            wait_for_timeout=90000,
                            capture_xhr='.*',
                            scroll_to_bottom=True,
                            scroll_delay=2000,
                            timeout=120000,
                            executable_path=self.chrome_path,
                        )

                        # Scrapling captures all XHR responses - check multiple possible attribute names
                        captured_list = None
                        # Check attribute exists even if it's empty
                        if hasattr(full_response, 'captured_xhr'):
                            captured_list = full_response.captured_xhr
                        elif hasattr(full_response, 'captured_requests'):
                            captured_list = full_response.captured_requests
                        elif hasattr(full_response, 'captured_responses'):
                            captured_list = full_response.captured_responses
                        elif hasattr(full_response, 'network_log'):
                            captured_list = full_response.network_log

                        # Also wait additional time for JavaScript to complete rendering and XHR to complete
                        # Wait for initial render
                        await asyncio.sleep(5)
                        # After scrolling, wait more for XHR requests to complete
                        await asyncio.sleep(10)

                        logger.debug(f"[Xiaohongshu Debug] captured_list exists: {captured_list is not None}, length: {len(captured_list) if captured_list else 0}")
                        if captured_list:
                            logger.info(f"[Xiaohongshu] Found {len(captured_list)} captured XHR responses")
                            # Print first few URLs for debugging
                            for i, captured in enumerate(list(captured_list)[:5]):
                                url = captured.url
                                logger.debug(f"[Xiaohongshu Debug]   XHR {i+1}: {url[:80]}...")

                        # If no XHR captured, try JavaScript evaluation to get data directly from browser
                        if not captured_list or len(captured_list) == 0:
                            try:
                                logger.info(f"[Xiaohongshu] Trying JavaScript extraction from browser...")
                                # Scrapling exposes the page differently - we need to get it from the context
                                page = None
                                if hasattr(full_response, 'page'):
                                    page = full_response.page

                                if page:
                                    # Extract all noteIds from the page using JS
                                    js_extract = """
                                    function extractNoteIds() {
                                        var noteIds = [];
                                        // Search through all links on the page
                                        document.querySelectorAll('a').forEach(function(a) {
                                            var href = a.getAttribute('href');
                                            if (href && (href.includes('/discovery/item/') || href.includes('/note/'))) {
                                                var match = href.match(/\/(item|note)\/([0-9a-zA-Z]+)/);
                                                if (match && match[2] && match[2].length >= 6) {
                                                    if (!noteIds.includes(match[2])) {
                                                        noteIds.push(match[2]);
                                                    }
                                                }
                                            }
                                        });
                                        // Also search in JSON data embedded in scripts
                                        document.querySelectorAll('script').forEach(function(script) {
                                            var text = script.textContent;
                                            var regex = /note[_-]?[iI][dD]["']?\\s*[:=]\\s*["']?([0-9a-zA-Z]{6,})/g;
                                            var match;
                                            while ((match = regex.exec(text)) !== null) {
                                                if (match[1] && !noteIds.includes(match[1])) {
                                                    noteIds.push(match[1]);
                                                }
                                            }
                                        });
                                        return JSON.stringify(noteIds);
                                    }
                                    return extractNoteIds();
                                    """
                                    try:
                                        note_ids = await page.evaluate(js_extract)
                                        note_ids = json.loads(note_ids)
                                        for note_id in note_ids:
                                            note_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}"
                                            if note_url not in note_urls:
                                                note_urls.append(note_url)
                                        logger.info(f"[Xiaohongshu] Extracted {len(note_urls)} noteIds via JavaScript")
                                    except Exception as e:
                                        logger.error(f"[Xiaohongshu] JavaScript extraction failed: {e}")
                                else:
                                    logger.info(f"[Xiaohongshu] Could not get browser page for JS extraction")
                            except Exception as e:
                                logger.info(f"[Xiaohongshu] Browser extraction error: {e}")
                            if captured_list:
                                for captured in captured_list:
                                    # Check if this is a search API response
                                    request_url = captured.url
                                    if ('search' in request_url or 'notes' in request_url) and ('AI' in request_url or keyword_or_url in request_url):
                                        try:
                                            # Response body is already available
                                            body = captured.text
                                            if body:
                                                try:
                                                    data = json.loads(body)
                                                    # Extract note ids from various response formats
                                                    items = []
                                                    if 'data' in data and 'items' in data['data']:
                                                        items = data['data']['items']
                                                    elif 'data' in data and 'notes' in data['data']:
                                                        items = data['data']['notes']
                                                    elif 'items' in data:
                                                        items = data['items']
                                                    elif isinstance(data, list):
                                                        items = data

                                                    for item in items:
                                                        note_id = (
                                                            item.get('note_id') or
                                                            item.get('noteId') or
                                                            item.get('id') or
                                                            (item.get('model') or {}).get('note_id') or
                                                            (item.get('model') or {}).get('noteId')
                                                        )
                                                        if note_id:
                                                            note_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}"
                                                            if note_url not in note_urls:
                                                                note_urls.append(note_url)
                                                except Exception as e:
                                                    continue
                                        except Exception as e:
                                            logger.warning(f"[Xiaohongshu] Warning: {e}")
                                            continue

                        # If we got nothing from captured XHR, fall back to HTML extraction
                        # Use unified scroll method to extract note IDs
                        xhs_patterns = [
                            re.compile(r'note[_-]?[iI][dD]["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})'),
                            re.compile(r'noteId["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})'),
                            re.compile(r'note_id["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})'),
                            re.compile(r'"firstNoteId"\s*:\s*"([0-9a-zA-Z]{6,})"'),
                            re.compile(r'/discovery/item/([0-9a-zA-Z]+)'),
                            re.compile(r'/note/([0-9a-zA-Z]+)'),
                            re.compile(r'/explore/([0-9a-zA-Z]+)'),
                            re.compile(r'item\/([0-9a-zA-Z]+)'),
                            re.compile(r'([0-9a-f]{24})'),
                        ]
                        all_matches = await self._scroll_and_extract_ids(
                            full_response,
                            xhs_patterns,
                            platform_label='Xiaohongshu',
                            max_scroll_passes=self.max_scroll_passes,
                            scroll_delay=self.scroll_delay,
                            target_count=self.scroll_target_count,
                            debug_html_path='debug_xiaohongshu_rendered_full.html',
                        )

                        # Get final HTML for __INITIAL_STATE__ extraction
                        html = ""
                        candidates = [
                            (full_response, 'html_content'),
                            (full_response, 'text'),
                            (full_response, 'content'),
                        ]
                        for obj, attr in candidates:
                            if not html and hasattr(obj, attr) and getattr(obj, attr):
                                content = getattr(obj, attr)
                                if isinstance(content, bytes):
                                    content = content.decode('utf-8', errors='ignore')
                                if len(content) > 100:
                                    html = content

                        logger.info(f"[Xiaohongshu] Falling back to HTML extraction, total candidate noteIds: {len(all_matches)}")

                        # Try to extract from embedded __INITIAL_STATE__ JSON
                        initial_state_match = re.search(r'window\.__INITIAL_STATE__\s*=\s*(\{.*?\});?\s*</script>', html)
                        if initial_state_match:
                            try:
                                initial_state = json.loads(initial_state_match.group(1))
                                if (
                                    'search' in initial_state and
                                    'feeds' in initial_state['search'] and
                                    isinstance(initial_state['search']['feeds'], list)
                                ):
                                    feeds = initial_state['search']['feeds']
                                    for feed in feeds:
                                        note_id = (
                                            feed.get('noteId') or
                                            feed.get('note_id') or
                                            feed.get('id') or
                                            (feed.get('note', {}) or {}).get('noteId') or
                                            (feed.get('model', {}) or {}).get('noteId')
                                        )
                                        if note_id and str(note_id) not in all_matches:
                                            all_matches.append(str(note_id))
                                elif 'note' in initial_state and 'noteDetailMap' in initial_state['note']:
                                    note_detail_map = initial_state['note']['noteDetailMap']
                                    for note_id in note_detail_map.keys():
                                        if len(note_id) >= 6 and note_id not in all_matches:
                                            all_matches.append(note_id)
                            except Exception as e:
                                logger.warning(f"[Xiaohongshu] Warning: {e}")

                        if len(all_matches) > 0:
                            unique_ids = list(dict.fromkeys(all_matches))
                            for note_id in unique_ids[:self.max_results_per_keyword]:
                                if len(str(note_id)) >= 6:
                                    note_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}"
                                    if note_url not in note_urls:
                                        note_urls.append(note_url)
                            logger.info(f"[Xiaohongshu] Found {len(note_urls)} unique noteIds via regex+initial_state")

                            # If regex didn't get enough, try DOM extraction
                            if not note_urls:
                                soup = BeautifulSoup(html, 'lxml')
                                selectors = [
                                    'a[href*="/discovery/item/"]',
                                    'a[href*="/note/"]',
                                    'a[href*="/item/"]',
                                    'a[href*="/explore/"]',
                                    '.note-container a',
                                    '.search-list a',
                                    '.feed-item a',
                                    '.note-item a',
                                    '.search-result a',
                                    '#app a',
                                    '.container a',
                                    'section a',
                                ]
                                for selector in selectors:
                                    links = soup.select(selector)
                                    for link in links:
                                        href = link.get('href')
                                        if href and not href.startswith('http'):
                                            note_url = 'https://www.xiaohongshu.com' + href
                                        elif href:
                                            note_url = href
                                        else:
                                            continue
                                        if ('discovery/item' in note_url or '/note/' in note_url) and note_url not in note_urls:
                                            note_urls.append(note_url)
                                if len(note_urls) > 0:
                                    logger.info(f"[Xiaohongshu] Found {len(note_urls)} notes via DOM extraction")
                        else:
                            logger.info(f"[Xiaohongshu] Extracted {len(note_urls)} notes from captured XHR")
                    except Exception as e:
                        logger.info(f"[Xiaohongshu] Error with direct XHR capture: {e}")
                        # Fall back to normal extraction
                        html = await self._fetch_page(url, cookie=search_cookie)
                        if html:
                            patterns = [
                                r'note[_-]?[iI][dD]["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})',
                                r'/discovery/item/([0-9a-zA-Z]+)',
                                r'/note/([0-9a-zA-Z]+)',
                            ]
                            all_matches = []
                            for pattern in patterns:
                                matches = re.findall(pattern, html)
                                all_matches.extend(matches)
                            if len(all_matches) > 0:
                                unique_ids = list(dict.fromkeys(all_matches))
                                for note_id in unique_ids[:self.max_results_per_keyword]:
                                    if len(note_id) >= 6:
                                        note_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}"
                                        if note_url not in note_urls:
                                            note_urls.append(note_url)
                else:
                    html = await self._fetch_page(url, cookie=search_cookie)
                    if html:
                        patterns = [
                            r'note[_-]?[iI][dD]["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})',
                            r'/discovery/item/([0-9a-zA-Z]+)',
                            r'/note/([0-9a-zA-Z]+)',
                        ]
                        all_matches = []
                        for pattern in patterns:
                            matches = re.findall(pattern, html)
                            all_matches.extend(matches)
                        if len(all_matches) > 0:
                            unique_ids = list(dict.fromkeys(all_matches))
                            for note_id in unique_ids[:self.max_results_per_keyword]:
                                if len(note_id) >= 6:
                                    note_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}"
                                    if note_url not in note_urls:
                                        note_urls.append(note_url)

                logger.info(f"[Xiaohongshu] Found {len(note_urls)} notes for keyword: {keyword_or_url}")

                if not note_urls:
                    logger.info(f"[Xiaohongshu] No notes found for keyword: {keyword_or_url}")
                    continue

            # Second-level crawling: fetch each individual note page concurrently
            previous_length = len(results)

            async def _parse_xiaohongshu_note(note_url: str, html: str) -> Optional[Dict]:
                soup = BeautifulSoup(html, 'lxml')
                note_id = note_url.split('/note/')[-1].split('?')[0] if '/note/' in note_url else None
                title_elem = soup.select_one('.title, .note-title, h1, .content-title, .note-content-title')
                title = title_elem.get_text(strip=True) if title_elem else ''
                author_elem = soup.select_one('.nickname, .user-name, .author-name, .username, .user-nickname')
                author = author_elem.get_text(strip=True) if author_elem else ''
                likes_elem = soup.select_one('.like-count, .liked, .like, .interact-like span, .like-wrapper span')
                likes = likes_elem.get_text(strip=True) if likes_elem else ''
                collects_elem = soup.select_one('.collect-count, .collected, .collect, .interact-collect span, .collect-wrapper span')
                collects = collects_elem.get_text(strip=True) if collects_elem else ''
                comments_elem = soup.select_one('.comment-count, .comment, .interact-comment span, .comment-wrapper span')
                comments = comments_elem.get_text(strip=True) if comments_elem else ''
                publish_time_elem = soup.select_one('.publish-time, .time, .note-time, .date, .create-time')
                publish_time = publish_time_elem.get_text(strip=True) if publish_time_elem else ''
                content_elem = soup.select_one('.content, .note-content, .desc, .description, .note-desc, .detail-desc')
                content = content_elem.get_text(strip=True) if content_elem else ''
                tags = []
                tag_elems = soup.select('.tag, .hash-tag, a[href*="/search_result?keyword="], .topic')
                for tag_elem in tag_elems:
                    tag_text = tag_elem.get_text(strip=True)
                    if tag_text and tag_text not in tags:
                        tags.append(tag_text)
                return {
                    'note_id': note_id,
                    'title': title,
                    'url': note_url,
                    'author': author,
                    'likes': likes,
                    'collects': collects,
                    'comments': comments,
                    'publish_time': publish_time,
                    'content': content,
                    'tags': tags,
                    'keyword': keyword_or_url,
                    'platform': 'xiaohongshu',
                }

            parsed = await self._fetch_details_concurrent(
                note_urls, _parse_xiaohongshu_note, max_concurrent=self.max_concurrent
            )
            for result in parsed:
                self._save_result('xiaohongshu', keyword_or_url, result)
                results.append(result)

            logger.info("[Xiaohongshu] Crawled %d results for: %s", len(results) - previous_length, keyword_or_url)

        return results

    async def crawl_douyin(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Douyin videos.

        Requires cookie for full access. Douyin uses heavy client-side rendering.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct video URL - crawl as single video
                video_urls = [keyword_or_url]
            else:
                # Search by keyword - Douyin uses heavy client-side rendering
                # Need full browser rendering to get content
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://www.douyin.com/search/{encoded_keyword}"

                await self._random_delay()

                video_urls = []

                # Use headless browser for complete rendering
                if self.use_stealth:
                    try:
                        proxy = self._get_next_proxy()
                        logger.info(f"[Douyin] Loading page and scrolling for content (this may take a while)...")
                        # Use mobile User-Agent to bypass detection
                        headers = {
                            'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1'
                        }
                        full_response = await StealthyFetcher.async_fetch(
                            url,
                            proxy=proxy,
                            headless=True,
                            headers=headers,
                            wait_for_selector='.search-container, .search-result-list, .feed-item, .video-card',
                            wait_for_timeout=90000,
                            scroll_to_bottom=True,
                            scroll_delay=2000,
                            timeout=120000,
                            executable_path=self.chrome_path,
                        )

                        # Use unified scroll method to extract video IDs
                        dy_patterns = [
                            re.compile(r'/video/([0-9]+)'),
                            re.compile(r'/note/([0-9]+)'),
                            re.compile(r'video_id["\']?\s*[:=]\s*["\']?([0-9]+)'),
                            re.compile(r'aweme_id["\']?\s*[:=]\s*["\']?([0-9]+)'),
                            re.compile(r'\b([0-9]{10,})\b'),
                        ]
                        all_matches = await self._scroll_and_extract_ids(
                            full_response,
                            dy_patterns,
                            platform_label='Douyin',
                            max_scroll_passes=self.max_scroll_passes,
                            scroll_delay=self.scroll_delay,
                            target_count=self.scroll_target_count,
                            debug_html_path='debug_douyin_rendered.html',
                        )

                        # Convert to full URLs
                        if len(all_matches) > 0:
                            unique_ids = list(dict.fromkeys(all_matches))
                            for video_id in unique_ids[:self.max_results_per_keyword]:
                                if str(video_id).isdigit() and len(str(video_id)) >= 10:
                                    video_url = f"https://www.douyin.com/video/{video_id}"
                                    if video_url not in video_urls:
                                        video_urls.append(video_url)
                            logger.info(f"[Douyin] Extracted {len(video_urls)} unique video ids via regex+scroll")
                    except Exception as e:
                        logger.info(f"[Douyin] Error with browser rendering: {e}")

                # If browser rendering didn't work, fall back to static extraction
                if not video_urls:
                    html = await self._fetch_page(url, cookie=search_cookie)
                    if not html:
                        continue

                    try:
                        soup = BeautifulSoup(html, 'lxml')
                        # Extract all video URLs from search page
                        # Douyin uses various patterns - try multiple selectors
                        video_links = soup.select('a[href*="/video/"], a[href*="/note/"]')
                        video_urls = []

                        for link in video_links:
                            href = link.get('href')
                            if href and not href.startswith('http'):
                                video_url = 'https://www.douyin.com' + href
                            elif href:
                                video_url = href
                            else:
                                continue

                            if video_url not in video_urls and ('/video/' in video_url or '/note/' in video_url):
                                video_urls.append(video_url)

                        logger.info(f"[Douyin] Found {len(video_urls)} videos for keyword: {keyword_or_url}")
                    except Exception as e:
                        logger.info(f"[Douyin] Error parsing search page: {e}")
                        continue

            # Second-level crawling: fetch each individual video page concurrently
            previous_length = len(results)

            async def _parse_douyin_video(video_url: str, html: str) -> Optional[Dict]:
                soup = BeautifulSoup(html, 'lxml')
                video_id = None
                if '/video/' in video_url:
                    video_id = video_url.split('/video/')[-1].split('?')[0]
                elif '/note/' in video_url:
                    video_id = video_url.split('/note/')[-1].split('?')[0]
                title_elem = soup.select_one('.video-title, .detail-title, .content-title, h1, .title, .video-info-title, .aweme-title, .desc-title')
                title = title_elem.get_text(strip=True) if title_elem else ''
                author_elem = soup.select_one('.author-name, .nickname, .user-name, .username, .video-author-name, .aweme-author-nickname, .author-info-name')
                author = author_elem.get_text(strip=True) if author_elem else ''
                like_elem = soup.select_one('.like-count, .digg-count, .count, .video-like span, .like-wrapper span, .praise-text, .like-num, .interact-item:first-child span, .action-left span:first-child')
                like_count = like_elem.get_text(strip=True) if like_elem else ''
                comment_elem = soup.select_one('.comment-count, .video-comment span, .comment-wrapper span, .comment-text, .comment-num, .interact-item:nth-child(2) span, .action-left span:nth-child(2)')
                comment_count = comment_elem.get_text(strip=True) if comment_elem else ''
                collect_elem = soup.select_one('.collect-count, .collect-wrapper span, .collect-text, .star-text, .collect-num, .interact-item:nth-child(3) span, .action-left span:nth-child(3)')
                collect_count = collect_elem.get_text(strip=True) if collect_elem else ''
                play_elem = soup.select_one('.play-count, .view-count, .watch-count, .video-play span, .play-text, .play-num, .play-info span, .video-view-count')
                play_count = play_elem.get_text(strip=True) if play_elem else ''
                desc_elem = soup.select_one('.video-desc, .desc, .description, .content, .video-info-desc, .aweme-desc, .detail-desc')
                description = desc_elem.get_text(strip=True) if desc_elem else ''
                publish_elem = soup.select_one('.publish-time, .video-time, .create-time, .time, .date, .video-publish-time, .aweme-time')
                publish_time = publish_elem.get_text(strip=True) if publish_elem else ''
                tags = []
                tag_elems = soup.select('.tag, .hash-tag, a[href*="/search/"], a[href*="/tag/"], .topic, .hashtag, .video-tag, .at-text')
                for tag_elem in tag_elems:
                    tag_text = tag_elem.get_text(strip=True)
                    if tag_text and tag_text not in tags:
                        tags.append(tag_text)
                return {
                    'video_id': video_id, 'title': title, 'url': video_url, 'author': author,
                    'like_count': like_count, 'comment_count': comment_count, 'collect_count': collect_count,
                    'play_count': play_count, 'description': description, 'publish_time': publish_time,
                    'tags': tags, 'keyword': keyword_or_url, 'platform': 'douyin',
                }

            parsed = await self._fetch_details_concurrent(
                video_urls, _parse_douyin_video, max_concurrent=self.max_concurrent
            )
            for result in parsed:
                self._save_result('douyin', keyword_or_url, result)
                results.append(result)

            logger.info("[Douyin] Crawled %d results for: %s", len(results) - previous_length, keyword_or_url)

        return results

    async def crawl_kuaishou(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Kuaishou videos.

        Requires cookie for full access. Kuaishou uses heavy client-side rendering.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct video URL - crawl as single video
                video_urls = [keyword_or_url]
            else:
                # Search by keyword - Kuaishou uses heavy client-side rendering
                # Need full browser rendering to get content
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://www.kuaishou.com/search/video?searchKey={encoded_keyword}"

                await self._random_delay()

                video_urls = []

                # Use headless browser for complete rendering
                if self.use_stealth:
                    try:
                        proxy = self._get_next_proxy()
                        logger.info(f"[Kuaishou] Loading page and scrolling for content (this may take a while)...")
                        # Use desktop User-Agent
                        headers = {
                            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                        }
                        full_response = await StealthyFetcher.async_fetch(
                            url,
                            proxy=proxy,
                            headless=True,
                            headers=headers,
                            wait_for_timeout=60000,
                            scroll_to_bottom=True,
                            scroll_delay=3000,
                            timeout=180000,
                            executable_path=self.chrome_path,
                        )

                        # Multiple scroll passes to load more content
                        max_scroll_passes = self.max_scroll_passes
                        target_unique_ids = self.scroll_target_count
                        unique_ids = set()  # Use set for automatic deduplication
                        html = ""

                        page = getattr(full_response, 'page', None)

                        # Use unified scroll method to extract video IDs
                        ks_patterns = [
                            re.compile(r'photoId["\']?\s*[:=]\s*["\']?([0-9a-z]{15,20})["\']?'),
                            re.compile(r'photo_id["\']?\s*[:=]\s*["\']?([0-9a-z]{15,20})["\']?'),
                            re.compile(r'video_id["\']?\s*[:=]\s*["\']?([0-9a-z]{15,20})["\']?'),
                            re.compile(r'["\']id["\']\s*:\s*["\']([0-9a-z]{15,20})["\']'),
                            re.compile(r'/short-video/([0-9a-z]{15,20})'),
                            re.compile(r'/photo/([0-9a-z]{15,20})'),
                            re.compile(r':\s*["\']([0-9a-z]{15,20})["\'][,\}]'),
                        ]
                        unique_ids = set(await self._scroll_and_extract_ids(
                            full_response,
                            ks_patterns,
                            platform_label='Kuaishou',
                            max_scroll_passes=self.max_scroll_passes,
                            scroll_delay=self.scroll_delay,
                            target_count=self.scroll_target_count,
                            use_set=True,
                            debug_html_path='debug_kuaishou_rendered.html',
                        ))

                        # Also extract from captured network requests (Kuaishou API responses)
                        if hasattr(full_response, 'captured_xhr') and full_response.captured_xhr:
                            for req in full_response.captured_xhr:
                                if hasattr(req, 'response_body') and req.response_body:
                                    try:
                                        body_str = req.response_body.decode('utf-8', errors='ignore') if isinstance(req.response_body, bytes) else str(req.response_body)
                                        for pattern in ks_patterns:
                                            req_matches = pattern.findall(body_str)
                                            unique_ids.update(req_matches)
                                    except Exception as e:
                                        logger.warning(f"[Kuaishou] Warning: {e}")

                        # Convert to full URLs - Kuaishou uses /short-video/ path
                        if len(unique_ids) > 0:
                            js_keywords = {'addeventlistener', 'removeeventlistener', 'visibilitychange',
                                         'unhandledrejection', 'beforeunload', 'onreadystatechange',
                                         'getelementsbytagname', 'insertadjacentelement', 'getelementbyid'}
                            for video_id in list(unique_ids)[:self.max_results_per_keyword]:
                                vid_str = str(video_id).lower()
                                digit_count = sum(c.isdigit() for c in vid_str)
                                letter_count = sum(c.isalpha() for c in vid_str)
                                if (len(vid_str) >= 15 and len(vid_str) <= 20 and
                                    digit_count >= 2 and letter_count >= 2 and
                                    not vid_str.isdigit() and
                                    not vid_str.isalpha() and
                                    vid_str not in js_keywords):
                                    video_url = f"https://www.kuaishou.com/short-video/{video_id}"
                                    video_urls.append(video_url)
                            logger.info(f"[Kuaishou] Extracted {len(video_urls)} valid unique video ids via regex+scroll")
                    except Exception as e:
                        logger.info(f"[Kuaishou] Error with browser rendering: {e}")

                # If browser rendering didn't work, fall back to static extraction
                if not video_urls:
                    html = await self._fetch_page(url, cookie=search_cookie)
                    if not html:
                        continue

                    try:
                        soup = BeautifulSoup(html, 'lxml')
                        # Extract all video URLs from search page
                        # Kuaishou uses various patterns - try multiple selectors
                        video_links = soup.select('a[href*="/short-video/"], a[href*="/photo/"], a[href*="/video/"]')
                        video_urls = []

                        for link in video_links:
                            href = link.get('href')
                            if href and not href.startswith('http'):
                                video_url = 'https://www.kuaishou.com' + href
                            elif href:
                                video_url = href
                            else:
                                continue

                            if video_url not in video_urls and ('/short-video/' in video_url or '/photo/' in video_url or '/video/' in video_url):
                                video_urls.append(video_url)

                        logger.info(f"[Kuaishou] Found {len(video_urls)} videos for keyword: {keyword_or_url}")
                    except Exception as e:
                        logger.info(f"[Kuaishou] Error parsing search page: {e}")
                        continue

            # Second-level crawling: fetch each individual video page concurrently
            previous_length = len(results)

            async def _parse_kuaishou_video(video_url: str, html: str) -> Optional[Dict]:
                soup = BeautifulSoup(html, 'lxml')
                video_id = None
                if '/short-video/' in video_url:
                    video_id = video_url.split('/short-video/')[-1].split('?')[0]
                elif '/photo/' in video_url:
                    video_id = video_url.split('/photo/')[-1].split('?')[0]
                elif '/video/' in video_url:
                    video_id = video_url.split('/video/')[-1].split('?')[0]
                title_elem = soup.select_one('.video-title, .detail-title, .content-title, h1, .title, .video-info-title, .work-title, .caption-title, .video-desc-title, .player-title')
                title = title_elem.get_text(strip=True) if title_elem else ''
                author_elem = soup.select_one('.author-name, .nickname, .user-name, .username, .video-author-name, .work-author-name, .user-nickname, .author-info-name, .profile-name')
                author = author_elem.get_text(strip=True) if author_elem else ''
                like_elem = soup.select_one('.like-count, .digg-count, .count, .video-like span, .like-wrapper span, .praise-text, .like-num, .interact-item:first-child span, .action-left span:first-child, .like-count-text, .btn-like .count, .like-number')
                like_count = like_elem.get_text(strip=True) if like_elem else ''
                comment_elem = soup.select_one('.comment-count, .video-comment span, .comment-wrapper span, .comment-text, .comment-num, .interact-item:nth-child(2) span, .action-left span:nth-child(2), .comment-count-text, .btn-comment .count, .comment-number')
                comment_count = comment_elem.get_text(strip=True) if comment_elem else ''
                play_elem = soup.select_one('.play-count, .view-count, .watch-count, .video-play span, .play-text, .play-num, .play-info span, .video-view-count, .view-number, .browse-count, .play-count-text')
                play_count = play_elem.get_text(strip=True) if play_elem else ''
                collect_elem = soup.select_one('.collect-count, .collect-count-num, .collect span, .collect-text, .interaction-collect-count, [data-e2y="collect"] span, .stat-collect')
                collect_count = collect_elem.get_text(strip=True) if collect_elem else ''
                desc_elem = soup.select_one('.video-desc, .desc, .description, .content, .video-info-desc, .work-desc, .detail-desc, .video-caption, .caption-text')
                description = desc_elem.get_text(strip=True) if desc_elem else ''
                publish_elem = soup.select_one('.publish-time, .video-time, .create-time, .time, .date, .video-publish-time, .work-time, .publish-date, .upload-time')
                publish_time = publish_elem.get_text(strip=True) if publish_elem else ''
                tags = []
                tag_elems = soup.select('.tag, .hash-tag, a[href*="/search/"], a[href*="/tag/"], a[href*="/topic/"], .topic, .hashtag, .video-tag, .at-text, .tag-item')
                for tag_elem in tag_elems:
                    tag_text = tag_elem.get_text(strip=True)
                    if tag_text and tag_text not in tags:
                        tags.append(tag_text)
                return {
                    'video_id': video_id, 'title': title, 'url': video_url, 'author': author,
                    'like_count': like_count, 'comment_count': comment_count, 'collect_count': collect_count,
                    'play_count': play_count, 'description': description, 'publish_time': publish_time,
                    'tags': tags, 'keyword': keyword_or_url, 'platform': 'kuaishou',
                }

            parsed = await self._fetch_details_concurrent(
                video_urls, _parse_kuaishou_video, max_concurrent=self.max_concurrent
            )
            for result in parsed:
                self._save_result('kuaishou', keyword_or_url, result)
                results.append(result)

            logger.info("[Kuaishou] Crawled %d results for: %s", len(results) - previous_length, keyword_or_url)

        return results

    async def crawl_taobao(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Taobao products.

        Taobao has very strict anti-scraping measures. Requires cookies and
        uses heavily obfuscated dynamic CSS classes that change frequently.
        Uses full browser rendering with multiple scroll passes to load content.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct product URL - crawl as single item
                product_urls = [keyword_or_url]
            else:
                # Search by keyword - Taobao uses heavy client-side rendering
                # Need full browser rendering to get content
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://s.taobao.com/search?q={encoded_keyword}"

                await self._random_delay()

                product_urls = []

                # Use headless browser for complete rendering
                if self.use_stealth:
                    try:
                        proxy = self._get_next_proxy()
                        logger.info(f"[Taobao] Loading page and scrolling for content (this may take a while)...")
                        # Use desktop User-Agent
                        headers = {
                            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                        }
                        full_response = await StealthyFetcher.async_fetch(
                            url,
                            proxy=proxy,
                            headless=True,
                            headers=headers,
                            wait_for_timeout=60000,
                            scroll_to_bottom=True,
                            scroll_delay=3000,
                            timeout=180000,
                            executable_path=self.chrome_path,
                        )

                        # Use unified scroll method to extract product IDs
                        tb_id_patterns = [
                            re.compile(r'/item\.htm\?[^\'"]*id=(\d{10,15})'),
                            re.compile(r'[?&]id=(\d{10,15})'),
                            re.compile(r'["\']nid["\']?\s*[:=]\s*["\']?(\d{10,15})["\']?'),
                            re.compile(r'["\']auctionNid["\']?\s*[:=]\s*["\']?(\d{10,15})["\']?'),
                            re.compile(r'["\']itemId["\']?\s*[:=]\s*["\']?(\d{10,15})["\']?'),
                        ]
                        _dup_filter_1 = re.compile(r'^(\d)\1{5,}')

                        def _tb_id_filter(match: str) -> bool:
                            return not _dup_filter_1.match(match) and not match.startswith('000')

                        unique_ids = set(await self._scroll_and_extract_ids(
                            full_response,
                            tb_id_patterns,
                            platform_label='Taobao',
                            max_scroll_passes=self.max_scroll_passes,
                            scroll_delay=self.scroll_delay,
                            target_count=self.scroll_target_count,
                            use_set=True,
                            id_filter=_tb_id_filter,
                            debug_html_path=os.path.join(self.output_dir, 'taobao', 'debug_rendered.html'),
                        ))

                        # Get final HTML for generic fallback
                        html = ""
                        page = getattr(full_response, 'page', None)
                        if page:
                            try:
                                html = await page.content()
                            except Exception as e:
                                logger.warning(f"[Taobao] Warning: {e}")
                        if not html:
                            candidates = [
                                (full_response, 'html_content'),
                                (full_response, 'text'),
                                (full_response, 'content'),
                            ]
                            for obj, attr in candidates:
                                if not html and hasattr(obj, attr) and getattr(obj, attr):
                                    content = getattr(obj, attr)
                                    if isinstance(content, bytes):
                                        content = content.decode('utf-8', errors='ignore')
                                    if len(content) > 100:
                                        html = content

                        # Generic fallback: capture any 10-15 digit numbers that look like product IDs
                        if len(unique_ids) < 10 and html:
                            generic_id_pattern = re.compile(r'\b(\d{10,15})\b')
                            _dup_filter_2 = re.compile(r'^(\d)\1{4,}')
                            generic_matches = generic_id_pattern.findall(html)
                            for match in generic_matches:
                                if not _dup_filter_2.match(match) and not match.startswith('00'):
                                    unique_ids.add(match)

                        # Convert to full URLs
                        unique_list = list(unique_ids)[:self.max_results_per_keyword]
                        for item_id in unique_list:
                            product_url = f"https://item.taobao.com/item.htm?id={item_id}"
                            product_urls.append(product_url)

                        logger.info(f"[Taobao] Found {len(product_urls)} unique products for keyword: {keyword_or_url}")

                    except Exception as e:
                        logger.info(f"[Taobao] Error with headless browser: {e}")
                        logger.info(f"[Taobao] Falling back to simple request...")
                        # Fallback: try simple request
                        html = await self._fetch_page(url, cookie=search_cookie)
                        if html:
                            try:
                                # Extract IDs using regex patterns directly
                                unique_ids = set()
                                patterns = [
                                    r'["\']nid["\']?\s*[:=]\s*["\']?(\d{10,15})["\']?',
                                    r'/item\.htm\?[^\'"]*id=(\d{10,15})',
                                ]
                                for pattern in patterns:
                                    matches = re.findall(pattern, html)
                                    for match in matches:
                                        if not re.match(r'^(\d)\1{5,}', match):
                                            unique_ids.add(match)
                                for item_id in unique_ids:
                                    product_urls.append(f"https://item.taobao.com/item.htm?id={item_id}")
                                logger.info(f"[Taobao] Found {len(product_urls)} products via fallback for keyword: {keyword_or_url}")
                            except Exception as e2:
                                logger.error(f"[Taobao] Fallback also failed: {e2}")
                                continue
                        else:
                            continue

            # Second-level crawling: fetch each individual product page concurrently
            previous_length = len(results)

            async def _parse_taobao_product(product_url: str, html: str) -> Optional[Dict]:
                soup = BeautifulSoup(html, 'lxml')

                # Extract item_id from URL (Taobao/Tmall pattern)
                item_id = None
                id_match = re.search(r'[?&]id=(\d+)', product_url)
                if id_match:
                    item_id = id_match.group(1)

                # Title - multiple selector fallbacks (Taobao changes classes frequently)
                title_elem = (
                    soup.select_one('.tb-main-title, .ItemHeader--mainTitle, .item-title, h1, '
                                    '.title, .goods-title, .product-title, .tm-title, '
                                    '.detail-title, .main-title, .item-name')
                )
                title = title_elem.get_text(strip=True) if title_elem else ''

                # Price - multiple selector fallbacks
                price_elem = (
                    soup.select_one('.tb-rmb-num, .tm-price, .price, .Price--priceText, '
                                    '.item-price, .goods-price, .product-price, '
                                    '.real-price, .sale-price, .price-now')
                )
                price = price_elem.get_text(strip=True) if price_elem else ''

                # Original price - multiple selector fallbacks
                original_price_elem = (
                    soup.select_one('.tb-promo-price, .origin-price, .original-price, '
                                    '.old-price, .line-through, .price-original, '
                                    '.tm-original-price, .reserve-price')
                )
                original_price = original_price_elem.get_text(strip=True) if original_price_elem else ''

                # Sales count - multiple selector fallbacks
                sales_elem = (
                    soup.select_one('.tb-sell-count, .sell-count, .sales-count, '
                                    '.sold-count, .month-sales, .ItemHeader--salesCount, '
                                    '.sale-num, .deal-cnt, .sold-num')
                )
                sales_count = sales_elem.get_text(strip=True) if sales_elem else ''

                # Comment count - multiple selector fallbacks
                comment_elem = (
                    soup.select_one('.tb-rate-count, .rate-count, .comment-count, '
                                    '.review-count, .ItemHeader--commentCount, '
                                    '.rate-num, .tm-rate-count')
                )
                comment_count = comment_elem.get_text(strip=True) if comment_elem else ''

                # Collect count - multiple selector fallbacks
                collect_elem = (
                    soup.select_one('.tb-fav-count, .collect-count, .fav-count, '
                                    '.favorite-count, .mark-count, .J_CollectCount')
                )
                collect_count = collect_elem.get_text(strip=True) if collect_elem else ''

                # Author/Seller name - multiple selector fallbacks
                author_elem = (
                    soup.select_one('.tb-shop-name, .shop-name, .seller-name, '
                                    '.store-name, .ShopHeader--title, .nick, '
                                    '.user-name, .shop-info-name, .tm-shop-name')
                )
                author_name = author_elem.get_text(strip=True) if author_elem else ''

                # Extract shop name separately
                shop_elem = soup.select_one('.tb-shop-name, .shop-name, .store-name, .ShopHeader--title, .shop-info-name, .tm-shop-name')
                shop_name = shop_elem.get_text(strip=True) if shop_elem else ''

                # Location - multiple selector fallbacks
                location_elem = (
                    soup.select_one('.tb-location, .location, .item-location, '
                                    '.delivery-place, .ship-from, .region, '
                                    '.province-city, .area')
                )
                location = location_elem.get_text(strip=True) if location_elem else ''

                # Description preview - multiple selector fallbacks
                desc_elem = (
                    soup.select_one('.tb-item-desc, .item-desc, .description, '
                                    '.goods-desc, .product-desc, .detail-desc, '
                                    '.sub-title, .ItemHeader--subTitle')
                )
                description_preview = desc_elem.get_text(strip=True)[:500] if desc_elem else ''

                # Image URLs - multiple selector fallbacks
                image_urls = []
                img_elems = soup.select(
                    '.tb-gallery img, #J_ImgBooth, .item-gallery img, '
                    '.goods-image img, .product-image img, .ItemGallery--img, '
                    '.thumb img, .pic img, img[src*="alicdn.com"]'
                )
                for img_elem in img_elems:
                    img_src = img_elem.get('src') or img_elem.get('data-src') or ''
                    if img_src:
                        if img_src.startswith('//'):
                            img_src = 'https:' + img_src
                        if img_src not in image_urls:
                            image_urls.append(img_src)

                # Tags - extract category and attribute tags
                tags = []
                tag_elems = soup.select(
                    '.tb-categ, .category, .item-categ, .attr, '
                    '.tags span, .item-tags, .property, .sku-name'
                )
                for tag_elem in tag_elems:
                    tag_text = tag_elem.get_text(strip=True)
                    if tag_text and tag_text not in tags:
                        tags.append(tag_text)

                return {
                    'item_id': item_id,
                    'title': title,
                    'price': price,
                    'original_price': original_price,
                    'sales_count': sales_count,
                    'comment_count': comment_count,
                    'collect_count': collect_count,
                    'author_name': author_name,
                    'shop_name': shop_name,
                    'location': location,
                    'description_preview': description_preview,
                    'image_urls': image_urls,
                    'tags': tags,
                    'url': product_url,
                    'keyword': keyword_or_url,
                    'platform': 'taobao',
                }

            parsed = await self._fetch_details_concurrent(
                product_urls, _parse_taobao_product, max_concurrent=self.max_concurrent
            )
            for result in parsed:
                self._save_result('taobao', keyword_or_url, result)
                results.append(result)

            logger.info(f"[Taobao] Crawled {len(results) - previous_length} results for: {keyword_or_url}")

        return results

    async def crawl_jd(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl JD products.

        JD uses dynamic rendering and frequently changes CSS class names.
        Requires cookies for full access to product details and search results.
        Uses full browser rendering with multiple scroll passes to load content.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct product URL - crawl as single item
                product_urls = [keyword_or_url]
            else:
                # Search by keyword - JD uses heavy client-side rendering
                # Need full browser rendering to get content
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                # Use JD's AJAX search endpoint which may be less protected
                url = f"https://search.jd.com/Search?keyword={encoded_keyword}&enc=utf-8"

                await self._random_delay()

                product_urls = []

                # Use headless browser for complete rendering
                if self.use_stealth:
                    try:
                        proxy = self._get_next_proxy()
                        logger.info(f"[JD] Loading page and scrolling for content (this may take a while)...")
                        # Use desktop User-Agent with proper headers
                        headers = {
                            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                        }

                        logger.info("[JD] Loading search results via AJAX endpoint...")
                        full_response = await StealthyFetcher.async_fetch(
                            url,
                            proxy=proxy,
                            headless=True,
                            headers=headers,
                            wait_for_timeout=30000,
                            scroll_to_bottom=True,
                            scroll_delay=3000,
                            timeout=120000,
                            executable_path=self.chrome_path,
                        )

                        # Use unified scroll method to extract product IDs
                        jd_id_patterns = [
                            re.compile(r'item\.jd\.com/(\d{10,12})'),
                            re.compile(r'joybuy\.com/[^?]*-jd_(\d{10,12})\.html'),
                            re.compile(r'["\']skuId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
                            re.compile(r'["\']wareId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
                            re.compile(r'["\']productId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
                            re.compile(r'["\']itemId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
                            re.compile(r'/(\d{10,12})\.html'),
                        ]
                        _dup_filter_1 = re.compile(r'^(\d)\1{5,}')

                        def _jd_id_filter(match: str) -> bool:
                            return not _dup_filter_1.match(match) and not match.startswith('000')

                        unique_ids = set(await self._scroll_and_extract_ids(
                            full_response,
                            jd_id_patterns,
                            platform_label='JD',
                            max_scroll_passes=self.max_scroll_passes,
                            scroll_delay=self.scroll_delay,
                            target_count=self.scroll_target_count,
                            use_set=True,
                            id_filter=_jd_id_filter,
                            debug_html_path=os.path.join(self.output_dir, 'jd', 'debug_rendered.html'),
                        ))

                        # Get final HTML for generic fallback
                        html = ""
                        page = getattr(full_response, 'page', None)
                        if page:
                            try:
                                html = await page.content()
                            except Exception as e:
                                logger.warning(f"[JD] Warning: {e}")
                        if not html:
                            candidates = [
                                (full_response, 'html_content'),
                                (full_response, 'text'),
                                (full_response, 'content'),
                            ]
                            for obj, attr in candidates:
                                if not html and hasattr(obj, attr) and getattr(obj, attr):
                                    content = getattr(obj, attr)
                                    if isinstance(content, bytes):
                                        content = content.decode('utf-8', errors='ignore')
                                    if len(content) > 100:
                                        html = content

                        # Generic fallback: capture any 10-12 digit numbers that look like product IDs
                        if len(unique_ids) < 10 and html:
                            generic_id_pattern = re.compile(r'\b(\d{10,12})\b')
                            _dup_filter_2 = re.compile(r'^(\d)\1{4,}')
                            generic_matches = generic_id_pattern.findall(html)
                            for match in generic_matches:
                                if not _dup_filter_2.match(match) and not match.startswith('00'):
                                    unique_ids.add(match)

                        # Convert to full URLs
                        unique_list = list(unique_ids)[:self.max_results_per_keyword]
                        for item_id in unique_list:
                            product_url = f"https://item.jd.com/{item_id}.html"
                            product_urls.append(product_url)

                        logger.info(f"[JD] Found {len(product_urls)} unique products for keyword: {keyword_or_url}")

                    except Exception as e:
                        logger.info(f"[JD] Error with headless browser: {e}")
                        logger.info(f"[JD] Falling back to simple request...")
                        # Fallback: try simple request
                        html = await self._fetch_page(url, cookie=search_cookie)
                        if html:
                            try:
                                soup = BeautifulSoup(html, 'lxml')
                                # Extract all product URLs from search page
                                product_links = soup.select('.gl-item a[href*="item.jd.com"], .p-img a[href*="item.jd.com"]')
                                for link in product_links:
                                    href = link.get('href')
                                    if not href:
                                        continue
                                    if href.startswith('//'):
                                        product_url = 'https:' + href
                                    elif href.startswith('http'):
                                        product_url = href
                                    elif 'item.jd.com' in href:
                                        product_url = 'https:' + href if href.startswith('/') else 'https://' + href
                                    else:
                                        product_url = 'https://item.jd.com' + href

                                    if product_url not in product_urls and 'item.jd.com' in product_url:
                                        product_urls.append(product_url)
                                logger.info(f"[JD] Found {len(product_urls)} products for keyword: {keyword_or_url}")
                            except Exception as e2:
                                logger.info(f"[JD] Error parsing search page: {e2}")
                else:
                    # Stealth mode disabled - use simple request
                    html = await self._fetch_page(url, cookie=search_cookie)
                    if not html:
                        continue
                    try:
                        soup = BeautifulSoup(html, 'lxml')
                        product_links = soup.select('.gl-item a[href*="item.jd.com"], .p-img a[href*="item.jd.com"]')
                        for link in product_links:
                            href = link.get('href')
                            if not href:
                                continue
                            if href.startswith('//'):
                                product_url = 'https:' + href
                            elif href.startswith('http'):
                                product_url = href
                            elif 'item.jd.com' in href:
                                product_url = 'https:' + href if href.startswith('/') else 'https://' + href
                            else:
                                product_url = 'https://item.jd.com' + href

                            if product_url not in product_urls and 'item.jd.com' in product_url:
                                product_urls.append(product_url)
                        logger.info(f"[JD] Found {len(product_urls)} products for keyword: {keyword_or_url}")
                    except Exception as e:
                        logger.info(f"[JD] Error parsing search page: {e}")
                        continue

            # Second-level crawling: fetch each individual product page concurrently
            previous_length = len(results)

            async def _parse_jd_product(product_url: str, html: str) -> Optional[Dict]:
                soup = BeautifulSoup(html, 'lxml')

                # Extract item_id from URL (JD pattern)
                item_id = None
                id_match = re.search(r'item\.jd\.com/(\d+)', product_url)
                if id_match:
                    item_id = id_match.group(1)

                # Title - multiple selector fallbacks (JD changes classes frequently)
                title_elem = (
                    soup.select_one('.sku-name, .itemInfo-name h1, .p-name, .product-title, '
                                    '.goods-title, .name, h1, .title, .item-title, '
                                    '.detail-title, .main-title, .product-name')
                )
                title = title_elem.get_text(strip=True) if title_elem else ''

                # Price - multiple selector fallbacks
                price_elem = (
                    soup.select_one('.p-price .price, .price, .J_price, .p-price, '
                                    '.item-price, .goods-price, .product-price, '
                                    '.real-price, .sale-price, .price-now, .jd-price')
                )
                price = price_elem.get_text(strip=True) if price_elem else ''

                # Original price - multiple selector fallbacks
                original_price_elem = (
                    soup.select_one('.p-origin-price, .origin-price, .original-price, '
                                    '.old-price, .line-through, .price-original, '
                                    '.market-price, .msrp, .reference-price')
                )
                original_price = original_price_elem.get_text(strip=True) if original_price_elem else ''

                # Comments count - multiple selector fallbacks
                comments_elem = (
                    soup.select_one('.comment-count, .comment-count a, .score-p, '
                                    '.review-count, .item-comment-count, '
                                    '.rate-count, .comment-num, .J_commentCount')
                )
                comments_count = comments_elem.get_text(strip=True) if comments_elem else ''

                # Good rate - multiple selector fallbacks
                good_rate_elem = (
                    soup.select_one('.good-rate, .percent-con, .rate, '
                                    '.positive-percent, .good-percent, '
                                    '.satisfaction, .rating-value, .goodrate')
                )
                good_rate = good_rate_elem.get_text(strip=True) if good_rate_elem else ''

                # Sales count - multiple selector fallbacks
                sales_elem = (
                    soup.select_one('.sell-count, .sales-count, .sold-count, '
                                    '.month-sales, .sale-num, .sold-num, '
                                    '.J_sellCount, .buy-num, .transaction-count')
                )
                sales_count = sales_elem.get_text(strip=True) if sales_elem else ''

                # Shop name - multiple selector fallbacks
                shop_name_elem = (
                    soup.select_one('.shop-name, .store-name, .seller-name, '
                                    '.ShopHeader--title, .nick, .shop-info-name, '
                                    '.jd-shop-name, .merchant-name, .store-info-name')
                )
                shop_name = shop_name_elem.get_text(strip=True) if shop_name_elem else ''

                # Shop ID - extract from shop links or data attributes
                shop_id = None
                shop_id_elem = (
                    soup.select_one('a[href*="mall.jd.com"], a[href*="shop.jd.com"], '
                                    'div[data-shopid], div[data-venderid]')
                )
                if shop_id_elem:
                    shop_href = shop_id_elem.get('href') or ''
                    shop_data_id = shop_id_elem.get('data-shopid') or shop_id_elem.get('data-venderid') or ''
                    if shop_data_id:
                        shop_id = shop_data_id
                    else:
                        shop_id_match = re.search(r'(?:shop|mall)\.jd\.com/(?:index|home)\.html\?shopId=(\d+)', shop_href)
                        if shop_id_match:
                            shop_id = shop_id_match.group(1)

                # Location - multiple selector fallbacks
                location_elem = (
                    soup.select_one('.location, .item-location, .delivery-place, '
                                    '.ship-from, .region, .province-city, '
                                    '.area, .stock-address, .J_location')
                )
                location = location_elem.get_text(strip=True) if location_elem else ''

                # Brand - multiple selector fallbacks
                brand_elem = (
                    soup.select_one('.brand, .p-brand, .item-brand, '
                                    '.product-brand, .goods-brand, '
                                    '#brand, .brand-name, .J_brand')
                )
                brand = brand_elem.get_text(strip=True) if brand_elem else ''

                # Description preview - multiple selector fallbacks
                desc_elem = (
                    soup.select_one('.item-desc, .description, .goods-desc, '
                                    '.product-desc, .detail-desc, '
                                    '.sub-title, .p-parameter, .parameter2')
                )
                description_preview = desc_elem.get_text(strip=True)[:500] if desc_elem else ''

                # Image URLs - multiple selector fallbacks
                image_urls = []
                img_elems = soup.select(
                    '.spec-items img, .preview-img img, #spec-img, '
                    '.item-gallery img, .goods-image img, .product-image img, '
                    '.thumb img, .pic img, img[src*="jd.com/img"], img[src*="360buyimg.com"]'
                )
                for img_elem in img_elems:
                    img_src = img_elem.get('src') or img_elem.get('data-src') or ''
                    if img_src:
                        if img_src.startswith('//'):
                            img_src = 'https:' + img_src
                        if img_src not in image_urls:
                            image_urls.append(img_src)

                return {
                    'item_id': item_id,
                    'title': title,
                    'price': price,
                    'original_price': original_price,
                    'comments_count': comments_count,
                    'good_rate': good_rate,
                    'sales_count': sales_count,
                    'shop_name': shop_name,
                    'shop_id': shop_id,
                    'location': location,
                    'brand': brand,
                    'description_preview': description_preview,
                    'image_urls': image_urls,
                    'url': product_url,
                    'keyword': keyword_or_url,
                    'platform': 'jd',
                }

            parsed = await self._fetch_details_concurrent(
                product_urls, _parse_jd_product, max_concurrent=self.max_concurrent
            )
            for result in parsed:
                self._save_result('jd', keyword_or_url, result)
                results.append(result)

            logger.info(f"[JD] Crawled {len(results) - previous_length} results for: {keyword_or_url}")

        return results

    async def crawl_bilibili(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Bilibili by keywords or URLs.

        Uses Bilibili public search API for better results when searching by keyword.
        Implements WBI signature required for all Bilibili public APIs since 2024.
        """
        # We need WBI signature for API access
        # Cache the keys once per crawl
        if not hasattr(self, '_bilibili_wbi_keys'):
            # Get WBI keys from nav endpoint
            # Use plain requests since StealthyFetcher is getting blocked
            try:
                nav_url = "https://api.bilibili.com/x/web-interface/nav"
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    'Referer': 'https://www.bilibili.com/',
                }

                response = requests.get(nav_url, headers=headers)
                nav_html = response.text
                nav_data = json.loads(nav_html)
                wbi_img = nav_data.get('data', {}).get('wbi_img', {})
                img_url = wbi_img.get('img_url', '')
                sub_url = wbi_img.get('sub_url', '')
                if img_url and sub_url:
                    # Extract the keys from URL
                    img_key = img_url.split('/')[-1].split('.')[0]
                    sub_key = sub_url.split('/')[-1].split('.')[0]
                    self._bilibili_wbi_keys = (img_key, sub_key)
                    logger.info(f"[Bilibili] Got WBI keys successfully")
                else:
                    logger.info("[Bilibili] Failed to get WBI keys, will proceed without")
                    self._bilibili_wbi_keys = None
                await self._random_delay()
            except Exception as e:
                logger.info(f"[Bilibili] Error getting WBI keys: {e}")
                self._bilibili_wbi_keys = None

        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct video page parsing
                url = keyword_or_url
                html = await self._fetch_page(url)
                if not html:
                    continue

                try:
                    soup = BeautifulSoup(html, 'lxml')

                    # Extract video page title
                    title_elem = soup.select_one('h1.video-title') or soup.select_one('.tit')
                    title = title_elem.get_text(strip=True) if title_elem else ''

                    # Extract description
                    desc_elem = soup.select_one('.desc-info') or soup.select_one('#v_desc') or soup.select_one('.video-desc')
                    description = desc_elem.get_text(strip=True) if desc_elem else ''

                    # Extract author/UP name
                    author_elem = soup.select_one('.up-name') or soup.select_one('.username') or soup.select_one('.name')
                    author = author_elem.get_text(strip=True) if author_elem else ''

                    # Extract view count
                    view_elem = soup.select_one('.view-text') or soup.select_one('.play-info .play') or soup.select_one('#view_count')
                    view_count = view_elem.get_text(strip=True) if view_elem else ''

                    # Extract like count
                    like_elem = soup.select_one('.like') or soup.select_one('.video-like .info-text') or soup.select_one('#like_count')
                    like_count = like_elem.get_text(strip=True) if like_elem else ''

                    result = {
                        'title': title,
                        'description': description,
                        'author': author,
                        'view_count': view_count,
                        'like_count': like_count,
                        'url': url,
                        'keyword': keyword_or_url,
                        'platform': 'bilibili',
                    }

                    self._save_result('bilibili', keyword_or_url, result)
                    results.append(result)
                    logger.info(f"[Bilibili] Crawled video: {title}")
                except Exception as e:
                    logger.info(f"[Bilibili] Error parsing video page: {e}")
            else:
                # Search using WBI-signed API
                import hashlib

                def md5(text: str) -> str:
                    return hashlib.md5(text.encode('utf-8')).hexdigest()

                encoded_keyword = quote(keyword_or_url)
                params = {
                    'keyword': encoded_keyword,
                    'page': 1,
                    'page_size': 42,
                    'search_type': 'video',
                    'order': 'totalrank'
                }

                # Add WBI signature if we have keys
                if self._bilibili_wbi_keys:
                    img_key, sub_key = self._bilibili_wbi_keys
                    # WBI signing process
                    wts = str(int(time.time()))
                    params['wts'] = wts

                    # Sort params and create string
                    sorted_params = sorted(params.items(), key=lambda x: x[0])
                    query_str = '&'.join([f"{k}={v}" for k, v in sorted_params])
                    # Add mix keys
                    md5_str = query_str + img_key + sub_key
                    w_rid = md5(md5_str)
                    params['w_rid'] = w_rid

                # Build URL
                api_url = "https://api.bilibili.com/x/web-interface/wbi/search/all/v2"
                api_url += '?' + '&'.join([f"{k}={v}" for k, v in params.items()])

                extra_headers = {
                    'Referer': 'https://search.bilibili.com/',
                    'Origin': 'https://search.bilibili.com'
                }

                await self._random_delay()

                # Use plain requests since StealthyFetcher is getting blocked
                html = None
                try:
                    headers = {
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                        'Referer': 'https://search.bilibili.com/',
                        'Origin': 'https://search.bilibili.com'
                    }
                    response = requests.get(api_url, headers=headers)
                    html = response.text
                except Exception as e:
                    logger.info(f"[Bilibili] API fetch error: {e}")

                if not html:
                    continue

                try:
                    data = json.loads(html)
                    if data.get('code') == 0:
                        # v2 API structure: data.result is a list of result blocks
                        # Each block can be of different types, find the video block
                        videos = []
                        result_list = data.get('data', {}).get('result', [])
                        for result_block in result_list:
                            if result_block.get('result_type') == 'video':
                                videos = result_block.get('data', [])
                                break

                        # If no data found in blocks, try direct extraction
                        if not videos and isinstance(result_list, list):
                            videos = [item for item in result_list if item.get('bvid')]

                        previous_length = len(results)

                        for video in videos:
                            try:
                                result = {
                                    'aid': video.get('aid'),
                                    'bvid': video.get('bvid'),
                                    'title': video.get('title'),
                                    'description': video.get('description'),
                                    'author': video.get('author'),
                                    'mid': video.get('mid'),
                                    'play': video.get('play'),
                                    'video_review': video.get('video_review'),
                                    'duration': video.get('duration'),
                                    'pubdate': video.get('pubdate'),
                                    'url': f"https://www.bilibili.com/video/{video.get('bvid')}",
                                    'pic': video.get('pic'),
                                    'keyword': keyword_or_url,
                                    'platform': 'bilibili',
                                }

                                self._save_result('bilibili', keyword_or_url, result)
                                results.append(result)
                            except Exception as e:
                                logger.info(f"[Bilibili] Error parsing API result: {e}")
                                continue

                        if len(results) - previous_length > 0:
                            logger.info(f"[Bilibili] Crawled {len(results) - previous_length} results for keyword: {keyword_or_url}")
                        else:
                            logger.info(f"[Bilibili] No video results for keyword: {keyword_or_url}")
                    else:
                        logger.info(f"[Bilibili] API error: {data.get('message')} (code: {data.get('code')})")
                except Exception as e:
                    logger.info(f"[Bilibili] Error parsing API response: {e}")

        return results

    # ------------------------------------------------------------------
    # Cookie helpers
    # ------------------------------------------------------------------

    # Platform -> (login_url, required_cookie_keys, extra_steps, validity)
    _COOKIE_GUIDES: Dict[str, Dict] = {
        'wechat': {
            'name': '微信公众号 (WeChat Public Account)',
            'login_url': 'https://mp.weixin.qq.com/',
            'required_keys': ['wxtokenkey', 'pass_ticket', 'appmsg_token'],
            'extra_steps': [
                '1. 打开 https://mp.weixin.qq.com/ 并扫码登录',
                '2. 进入任意公众号文章页面（如 https://mp.weixin.qq.com/s/xxxxx）',
                '3. F12 -> Network -> 刷新页面',
                '4. 点击第一个请求，在 Request Headers 中找到 Cookie',
            ],
            'validity': '约 2~4 小时（建议每次使用前重新获取）',
            'tips': '如果抓取时返回登录页，说明 Cookie 已过期，需要重新获取',
        },
        'xiaohongshu': {
            'name': '小红书 (Xiaohongshu)',
            'login_url': 'https://www.xiaohongshu.com/',
            'required_keys': ['web_session', 'webId', 'a1', 'xsecappid'],
            'extra_steps': [
                '1. 打开 https://www.xiaohongshu.com/ 并登录（支持手机号/微信/微博）',
                '2. 在首页搜索框输入任意关键词并搜索',
                '3. F12 -> Network -> 刷新页面',
                '4. 找到类似 "notes?keyword=xxx" 的请求，复制其 Cookie',
            ],
            'validity': '约 1~3 天',
            'tips': '小红书 Cookie 过期很快，建议配合 cookie_pool 使用多个账号轮换',
        },
        'douyin': {
            'name': '抖音 (Douyin)',
            'login_url': 'https://www.douyin.com/',
            'required_keys': ['sessionid', 'msToken', 'ttwid', 'odin_tt'],
            'extra_steps': [
                '1. 打开 https://www.douyin.com/ 并登录（手机号验证码最稳定）',
                '2. 在搜索框输入关键词搜索',
                '3. F12 -> Network -> 找到类似 "search?keyword=xxx" 的请求',
                '4. 右键该请求 -> Copy -> Copy as cURL，从中提取 Cookie 字段',
            ],
            'validity': '约 1~7 天',
            'tips': '抖音反爬非常严格，建议使用 cookie_pool 配合代理使用',
        },
        'kuaishou': {
            'name': '快手 (Kuaishou)',
            'login_url': 'https://www.kuaishou.com/',
            'required_keys': ['clientid', 'did', 'kuaishou.server.web_st', 'kuaishou.server.web_ph'],
            'extra_steps': [
                '1. 打开 https://www.kuaishou.com/ 并登录',
                '2. 搜索任意关键词',
                '3. F12 -> Network -> 找到类似 "search?searchKey=xxx" 的请求',
                '4. 复制该请求的 Cookie',
            ],
            'validity': '约 3~7 天',
            'tips': '快手 Cookie 相对耐用，但仍建议定期更新',
        },
        'taobao': {
            'name': '淘宝 (Taobao)',
            'login_url': 'https://login.taobao.com/',
            'required_keys': ['_tb_token_', 'cookie2', 'sg', 'cna', 'tk'],
            'extra_steps': [
                '1. 打开 https://login.taobao.com/ 并登录（扫码登录最稳定）',
                '2. 搜索任意商品关键词',
                '3. F12 -> Network -> 找到类似 "search?q=xxx" 的请求',
                '4. 复制该请求的完整 Cookie（淘宝 Cookie 很长，务必复制完整）',
            ],
            'validity': '约 1~3 天',
            'tips': '淘宝 Cookie 极易过期，且反爬极严。强烈建议使用 cookie_pool + 代理',
        },
        'jd': {
            'name': '京东 (JD)',
            'login_url': 'https://passport.jd.com/',
            'required_keys': ['thor', 'pwdt_id', 'shshshfp', 'shshshfpa', 'wlfstk_smdl'],
            'extra_steps': [
                '1. 打开 https://www.jd.com/ 并登录',
                '2. 搜索任意商品关键词',
                '3. F12 -> Network -> 找到类似 "s_new.php?keyword=xxx" 的请求',
                '4. 复制该请求的 Cookie',
            ],
            'validity': '约 3~7 天',
            'tips': '京东 Cookie 比淘宝耐用，但仍建议定期更新',
        },
    }

    async def _scroll_and_extract_ids(
        self,
        full_response,
        patterns: List[re.Pattern],
        *,
        platform_label: str = "",
        max_scroll_passes: int = 30,
        scroll_delay: float = 3.0,
        target_count: Optional[int] = None,
        use_set: bool = False,
        id_filter: Optional[Callable[[str], bool]] = None,
        debug_html_path: Optional[str] = None,
    ) -> List[str]:
        """Scroll a rendered page and extract IDs using regex patterns.

        Args:
            full_response: Response object from StealthyFetcher with .page attribute
            patterns: List of compiled regex patterns to extract IDs
            platform_label: Label used in log messages (e.g. "Xiaohongshu")
            max_scroll_passes: Number of scroll passes
            scroll_delay: Seconds to wait after each scroll
            target_count: Stop early when reaching this count (None = no limit)
            use_set: Use set for deduplication instead of list (preserves order)
            id_filter: Optional callable to validate extracted IDs
            debug_html_path: If self.debug is True, save final HTML to this path

        Returns:
            List of unique extracted ID strings
        """
        unique_ids: set[str] = set() if use_set else []
        page = getattr(full_response, 'page', None)
        html = ""
        prefix = f"[{platform_label}] " if platform_label else ""

        for scroll_pass in range(max_scroll_passes):
            if page:
                try:
                    await page.evaluate('window.scrollTo(0, document.body.scrollHeight);')
                except Exception as e:
                    logger.warning("%sScroll error: %s", prefix, e)

            await asyncio.sleep(scroll_delay)

            html = ""
            if page:
                try:
                    html = await page.content()
                except Exception as e:
                    logger.warning("%sPage content error: %s", prefix, e)

            if not html:
                candidates = [
                    (full_response, 'html_content'),
                    (full_response, 'text'),
                    (full_response, 'content'),
                ]
                for obj, attr in candidates:
                    if not html and hasattr(obj, attr) and getattr(obj, attr):
                        content = getattr(obj, attr)
                        if isinstance(content, bytes):
                            content = content.decode('utf-8', errors='ignore')
                        if len(content) > 100:
                            html = content

            for pattern in patterns:
                matches = pattern.findall(html)
                for match in matches:
                    if id_filter and not id_filter(match):
                        continue
                    if use_set:
                        unique_ids.add(match)
                    elif match not in unique_ids:
                        unique_ids.append(match)

            current_len = len(unique_ids)
            logger.info("%sScroll pass %d/%d: found %d unique IDs", prefix, scroll_pass + 1, max_scroll_passes, current_len)

            if target_count and current_len >= target_count:
                logger.info("%sReached target of %d unique IDs, stopping early", prefix, target_count)
                break

        if self.debug and debug_html_path and html:
            os.makedirs(os.path.dirname(debug_html_path), exist_ok=True) if os.path.dirname(debug_html_path) else None
            with open(debug_html_path, 'w', encoding='utf-8') as f:
                f.write(html)
            logger.debug("%sDebug HTML saved: %s (%d chars)", prefix, debug_html_path, len(html))

        return list(unique_ids)

    async def _fetch_details_concurrent(
        self,
        urls: List[str],
        parser: Callable,
        cookie: Optional[str] = None,
        max_concurrent: int = 5,
    ) -> List[Dict]:
        """Fetch and parse multiple detail pages concurrently.

        Args:
            urls: List of detail page URLs
            parser: Async callable(url, html) -> Dict that parses each page
            cookie: Optional cookie string
            max_concurrent: Max number of simultaneous requests

        Returns:
            List of parsed result dicts
        """
        semaphore = asyncio.Semaphore(max_concurrent)
        results = []

        async def _fetch_one(url: str) -> Optional[Dict]:
            async with semaphore:
                note_cookie = self._get_next_cookie() if self.cookie_pool else cookie
                html = await self._fetch_page(url, cookie=note_cookie)
                if not html:
                    return None
                try:
                    return await parser(url, html)
                except Exception as e:
                    logger.error("Error parsing %s: %s", url, e)
                    return None

        tasks = [_fetch_one(url) for url in urls]
        parsed = await asyncio.gather(*tasks)

        for result in parsed:
            if result:
                results.append(result)

        return results

    @staticmethod
    def get_cookie_guide(platform: str) -> None:
        """Print detailed cookie acquisition steps for the given platform.

        Args:
            platform: One of 'wechat', 'xiaohongshu', 'douyin', 'kuaishou',
                      'taobao', 'jd'. Pass 'all' to show all platforms.
        """
        guides = PachongCrawler._COOKIE_GUIDES
        if platform == 'all':
            for p in guides:
                PachongCrawler.get_cookie_guide(p)
                logger.info()
            return

        if platform not in guides:
            valid = ', '.join(guides.keys()) + ', all'
            logger.info(f"[CookieGuide] Unknown platform: '{platform}'")
            logger.info(f"[CookieGuide] Valid platforms: {valid}")
            return

        info = guides[platform]
        logger.info(f"{'=' * 60}")
        logger.info(f"  {info['name']} - Cookie 获取指南")
        logger.info(f"{'=' * 60}")
        logger.info()
        logger.info(f"登录地址: {info['login_url']}")
        logger.info()
        logger.info("操作步骤:")
        for step in info['extra_steps']:
            logger.info(f"  {step}")
        logger.info()
        logger.info("关键 Cookie 字段（至少包含一项即可）:")
        for key in info['required_keys']:
            logger.info(f"  - {key}")
        logger.info()
        logger.info(f"有效期: {info['validity']}")
        logger.info()
        logger.info(f"提示: {info['tips']}")
        logger.info(f"{'=' * 60}")

    @staticmethod
    def validate_cookie(platform: str, cookie: str) -> Dict[str, any]:
        """Validate that a cookie string contains required fields for a platform.

        Args:
            platform: One of 'wechat', 'xiaohongshu', 'douyin', 'kuaishou',
                      'taobao', 'jd'
            cookie: The raw cookie string copied from browser

        Returns:
            Dict with keys: valid (bool), found (list), missing (list), tips (str)
        """
        guides = PachongCrawler._COOKIE_GUIDES
        if platform not in guides:
            valid = ', '.join(guides.keys())
            return {
                'valid': False,
                'found': [],
                'missing': [],
                'tips': f"Unknown platform '{platform}'. Valid: {valid}",
            }

        required = guides[platform]['required_keys']
        cookie_lower = cookie.lower()
        found = [k for k in required if k.lower() in cookie_lower]
        missing = [k for k in required if k.lower() not in cookie_lower]

        if found:
            valid = True
            tips = (
                f"已检测到 {len(found)}/{len(required)} 个关键字段。"
                f"Cookie 看起来有效，可以尝试运行爬虫。"
            )
        else:
            valid = False
            tips = (
                f"未检测到任何关键字段 ({', '.join(required)})。"
                f"请确保复制了完整的 Cookie 字符串。"
            )

        # Additional heuristics
        if len(cookie) < 50 and not found:
            valid = False
            tips += " Cookie 长度过短，可能复制不完整。"

        return {
            'valid': valid,
            'found': found,
            'missing': missing,
            'tips': tips,
        }

    async def close(self) -> None:
        """Close browser and cleanup."""
        if hasattr(self, '_browser') and self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None

    def run(self, crawler_method, *args, **kwargs) -> List[Dict]:
        """Synchronous wrapper to run async crawler.

        Usage: crawler.run(crawler.crawl_xiaohongshu, ["keyword"])
        """
        import inspect
        if inspect.isfunction(crawler_method) and not inspect.ismethod(crawler_method):
            # Unbound method passed - bind self automatically
            return asyncio.run(crawler_method(self, *args, **kwargs))
        return asyncio.run(crawler_method(*args, **kwargs))
