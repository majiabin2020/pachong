import asyncio
import random
import time
import json
import os
import re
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
        except Exception:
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
        """Crawl Bilibili by keywords or URLs.

        Currently supports: search by keyword, get basic info.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            # Check if input is a direct video URL or keyword
            is_direct_url = keyword_or_url.startswith('http')

            if is_direct_url:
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
                    print(f"[Bilibili] Crawled video: {title}")
                except Exception as e:
                    print(f"[Bilibili] Error parsing video page: {e}")
            else:
                # Search results parsing
                url = f"https://search.bilibili.com/all?keyword={keyword_or_url}"
                html = await self._fetch_page(url)
                if not html:
                    continue

                try:
                    soup = BeautifulSoup(html, 'lxml')

                    # Find video cards in search results
                    video_cards = soup.select('.video-card')
                except Exception as e:
                    print(f"[Bilibili] Error parsing search page: {e}")
                    continue

                previous_length = len(results)
                for card in video_cards:
                    try:
                        title_elem = card.select_one('.title')
                        title = title_elem.get_text(strip=True) if title_elem else ''

                        link_elem = card.select_one('a')
                        if link_elem:
                            href = link_elem.get('href')
                            if href.startswith('//'):
                                link = 'https:' + href
                            elif href.startswith('http'):
                                link = href
                            else:
                                link = 'https://www.bilibili.com' + href
                        else:
                            link = ''

                        author_elem = card.select_one('.up-name')
                        author = author_elem.get_text(strip=True) if author_elem else ''

                        play_elem = card.select_one('.play-icon')
                        play_count = play_elem.get_text(strip=True) if play_elem else ''

                        result = {
                            'title': title,
                            'url': link,
                            'author': author,
                            'play_count': play_count,
                            'keyword': keyword_or_url,
                            'platform': 'bilibili',
                        }

                        self._save_result('bilibili', keyword_or_url, result)
                        results.append(result)
                    except Exception as e:
                        print(f"[Bilibili] Error parsing card: {e}")
                        continue

                print(f"[Bilibili] Crawled {len(results) - previous_length} results for keyword: {keyword_or_url}")

        return results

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
