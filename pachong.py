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
from urllib.parse import quote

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

    async def _fetch_page(self, url: str, cookie: Optional[str] = None) -> Optional[str]:
        """Fetch page content using StealthyFetcher.

        Uses proxy rotation, cookie pool, and random delay.
        Returns None if login is detected (cookie invalid).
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

            # Build headers with cookie if provided
            extra_kwargs = {}
            if cookie:
                extra_kwargs['headers'] = {
                    'Cookie': cookie
                }

            if self.use_stealth:
                # Full stealth mode with browser
                response = await self._fetcher.async_fetch(
                    url,
                    proxy=proxy,
                    headless=True,
                    **extra_kwargs
                )
            else:
                # Lightweight fetch mode
                response = await asyncio.to_thread(
                    self._fetcher.fetch,
                    url,
                    proxy=proxy,
                    fetch_mode=FetchMode.FAST_MODE,
                    **extra_kwargs
                )

            # Check for login prompts indicating invalid cookie
            content = response.text
            login_keywords = ["需要登录", "请登录", "扫码登录", "登录后查看"]
            if any(keyword in content for keyword in login_keywords):
                print(f"[Cookie] Login required detected for {url}, marking cookie invalid")
                if cookie:
                    self._mark_cookie_invalid(cookie)
                return None

            if self.enable_deduplication:
                self._seen_urls.add(url)

            return content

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
    async def crawl_wechat(self, urls: List[str]) -> List[Dict]:
        """Crawl WeChat public account articles.

        Requires authenticated cookie from mp.weixin.qq.com.
        Supports:
        - Search/collection page (multiple articles): loop over .weui_media_box elements
        - Direct article URL (single article): process .rich_media as one article
        """
        results = []

        for url in urls:
            # All inputs are URLs - WeChat requires authentication for search
            # Get fresh cookie for each request (previous may have been marked invalid)
            cookie = self._get_next_cookie()
            html = await self._fetch_page(url, cookie=cookie)
            if not html:
                continue

            try:
                soup = BeautifulSoup(html, 'lxml')
                page_results = []

                # Case 1: Multiple articles on search/collection page
                collection_articles = soup.select('.weui_media_box')
                if collection_articles:
                    for article in collection_articles:
                        try:
                            title_elem = article.select_one('.weui_media_title')
                            title = title_elem.get_text(strip=True) if title_elem else ''

                            link_elem = article.select_one('a[href*="mp.weixin.qq.com/s/"]')
                            if not link_elem:
                                continue  # Skip if no article link found
                            link = link_elem.get('href')
                            if link and not link.startswith('http'):
                                link = 'https://mp.weixin.qq.com' + link

                            # Author is usually in .weui_media_author or first .weui_media_extra_info
                            author_elem = article.select_one('.weui_media_author')
                            if not author_elem:
                                author_elems = article.select('.weui_media_extra_info')
                                author_elem = author_elems[0] if len(author_elems) > 0 else None
                            author = author_elem.get_text(strip=True) if author_elem else ''

                            # Date is usually in .weui_media_dt or second .weui_media_extra_info
                            date_elem = article.select_one('.weui_media_dt')
                            if not date_elem:
                                date_elems = article.select('.weui_media_extra_info')
                                date_elem = date_elems[1] if len(date_elems) > 1 else None
                            publish_date = date_elem.get_text(strip=True) if date_elem else ''

                            # Collection pages don't have full content
                            content = ''

                            result = {
                                'title': title,
                                'url': link,
                                'author': author,
                                'publish_date': publish_date,
                                'content_preview': content,
                                'keyword': url,
                                'platform': 'wechat',
                            }

                            self._save_result('wechat', url, result)
                            page_results.append(result)
                        except Exception as e:
                            print(f"[WeChat] Error parsing collection article: {e}")
                            continue

                # Case 2: Direct article page - single article
                else:
                    rich_media = soup.select_one('.rich_media')
                    if rich_media:
                        try:
                            title_elem = rich_media.select_one('.rich_media_title')
                            title = title_elem.get_text(strip=True) if title_elem else ''

                            # Direct article URL - use the page URL
                            link = url

                            author_elem = rich_media.select_one('.rich_media_meta_text')
                            author = author_elem.get_text(strip=True) if author_elem else ''

                            date_elem = rich_media.select_one('#post-date')
                            publish_date = date_elem.get_text(strip=True) if date_elem else ''

                            content_elem = rich_media.select_one('.rich_media_content')
                            if content_elem:
                                full_content = content_elem.get_text(strip=True)
                                if len(full_content) > 500:
                                    content = full_content[:500] + '...'
                                else:
                                    content = full_content
                            else:
                                content = ''

                            result = {
                                'title': title,
                                'url': link,
                                'author': author,
                                'publish_date': publish_date,
                                'content_preview': content,
                                'keyword': url,
                                'platform': 'wechat',
                            }

                            self._save_result('wechat', url, result)
                            page_results.append(result)
                        except Exception as e:
                            print(f"[WeChat] Error parsing single article: {e}")

                results.extend(page_results)
                print(f"[WeChat] Crawled {len(page_results)} articles from {url}")
            except Exception as e:
                print(f"[WeChat] Error parsing page: {e}")

        print(f"[WeChat] Total crawled: {len(results)} results")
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
                # Search by keyword - first crawl search page to get note list
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://www.xiaohongshu.com/search_result?keyword={encoded_keyword}"

                html = await self._fetch_page(url, cookie=search_cookie)
                if not html:
                    continue

                try:
                    soup = BeautifulSoup(html, 'lxml')
                    # Extract all note URLs from search page
                    note_links = soup.select('a[href*="/note/"]')
                    note_urls = []

                    for link in note_links:
                        href = link.get('href')
                        if href and not href.startswith('http'):
                            note_url = 'https://www.xiaohongshu.com' + href
                        elif href:
                            note_url = href
                        else:
                            continue

                        if note_url not in note_urls:
                            note_urls.append(note_url)

                    print(f"[Xiaohongshu] Found {len(note_urls)} notes for keyword: {keyword_or_url}")
                except Exception as e:
                    print(f"[Xiaohongshu] Error parsing search page: {e}")
                    continue

            # Second-level crawling: fetch each individual note page
            previous_length = len(results)

            for note_url in note_urls:
                try:
                    # Get fresh cookie for each note
                    note_cookie = self._get_next_cookie()

                    # Fetch individual note page
                    html = await self._fetch_page(note_url, cookie=note_cookie)
                    if not html:
                        continue

                    soup = BeautifulSoup(html, 'lxml')

                    # Extract note_id
                    note_id = note_url.split('/note/')[-1].split('?')[0] if '/note/' in note_url else None

                    # Title - multiple selector fallbacks
                    title_elem = soup.select_one('.title, .note-title, h1, .content-title, .note-content-title')
                    title = title_elem.get_text(strip=True) if title_elem else ''

                    # Author - multiple selector fallbacks
                    author_elem = soup.select_one('.nickname, .user-name, .author-name, .username, .user-nickname')
                    author = author_elem.get_text(strip=True) if author_elem else ''

                    # Likes - multiple selector fallbacks
                    likes_elem = soup.select_one('.like-count, .liked, .like, .interact-like span, .like-wrapper span')
                    likes = likes_elem.get_text(strip=True) if likes_elem else ''

                    # Collects - multiple selector fallbacks
                    collects_elem = soup.select_one('.collect-count, .collected, .collect, .interact-collect span, .collect-wrapper span')
                    collects = collects_elem.get_text(strip=True) if collects_elem else ''

                    # Comments - multiple selector fallbacks
                    comments_elem = soup.select_one('.comment-count, .comment, .interact-comment span, .comment-wrapper span')
                    comments = comments_elem.get_text(strip=True) if comments_elem else ''

                    # Publish time - multiple selector fallbacks
                    publish_time_elem = soup.select_one('.publish-time, .time, .note-time, .date, .create-time')
                    publish_time = publish_time_elem.get_text(strip=True) if publish_time_elem else ''

                    # Content - multiple selector fallbacks
                    content_elem = soup.select_one('.content, .note-content, .desc, .description, .note-desc, .detail-desc')
                    content = content_elem.get_text(strip=True) if content_elem else ''

                    # Tags - extract all hashtags
                    tags = []
                    tag_elems = soup.select('.tag, .hash-tag, a[href*="/search_result?keyword="], .topic')
                    for tag_elem in tag_elems:
                        tag_text = tag_elem.get_text(strip=True)
                        if tag_text and tag_text not in tags:
                            tags.append(tag_text)

                    result = {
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

                    self._save_result('xiaohongshu', keyword_or_url, result)
                    results.append(result)
                except Exception as e:
                    print(f"[Xiaohongshu] Error crawling note {note_url}: {e}")
                    continue

            print(f"[Xiaohongshu] Crawled {len(results) - previous_length} results for: {keyword_or_url}")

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
                # Search by keyword - first crawl search page to get video list
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://www.douyin.com/search/{encoded_keyword}"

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

                    print(f"[Douyin] Found {len(video_urls)} videos for keyword: {keyword_or_url}")
                except Exception as e:
                    print(f"[Douyin] Error parsing search page: {e}")
                    continue

            # Second-level crawling: fetch each individual video page
            previous_length = len(results)

            for video_url in video_urls:
                try:
                    # Get fresh cookie for each video
                    video_cookie = self._get_next_cookie()

                    # Fetch individual video page
                    html = await self._fetch_page(video_url, cookie=video_cookie)
                    if not html:
                        continue

                    soup = BeautifulSoup(html, 'lxml')

                    # Extract video_id
                    video_id = None
                    if '/video/' in video_url:
                        video_id = video_url.split('/video/')[-1].split('?')[0]
                    elif '/note/' in video_url:
                        video_id = video_url.split('/note/')[-1].split('?')[0]

                    # Title - multiple selector fallbacks (Douyin changes classes frequently)
                    title_elem = (
                        soup.select_one('.video-title, .detail-title, .content-title, h1, .title, '
                                        '.video-info-title, .aweme-title, .desc-title')
                    )
                    title = title_elem.get_text(strip=True) if title_elem else ''

                    # Author - multiple selector fallbacks
                    author_elem = (
                        soup.select_one('.author-name, .nickname, .user-name, .username, '
                                        '.video-author-name, .aweme-author-nickname, .author-info-name')
                    )
                    author = author_elem.get_text(strip=True) if author_elem else ''

                    # Like count - multiple selector fallbacks
                    like_elem = (
                        soup.select_one('.like-count, .digg-count, .count, .video-like span, '
                                        '.like-wrapper span, .praise-text, .like-num, '
                                        '.interact-item:first-child span, .action-left span:first-child')
                    )
                    like_count = like_elem.get_text(strip=True) if like_elem else ''

                    # Comment count - multiple selector fallbacks
                    comment_elem = (
                        soup.select_one('.comment-count, .video-comment span, .comment-wrapper span, '
                                        '.comment-text, .comment-num, .interact-item:nth-child(2) span, '
                                        '.action-left span:nth-child(2)')
                    )
                    comment_count = comment_elem.get_text(strip=True) if comment_elem else ''

                    # Collect count - multiple selector fallbacks
                    collect_elem = (
                        soup.select_one('.collect-count, .collect-wrapper span, .collect-text, '
                                        '.star-text, .collect-num, .interact-item:nth-child(3) span, '
                                        '.action-left span:nth-child(3)')
                    )
                    collect_count = collect_elem.get_text(strip=True) if collect_elem else ''

                    # Play count - multiple selector fallbacks
                    play_elem = (
                        soup.select_one('.play-count, .view-count, .watch-count, .video-play span, '
                                        '.play-text, .play-num, .play-info span, .video-view-count')
                    )
                    play_count = play_elem.get_text(strip=True) if play_elem else ''

                    # Description - multiple selector fallbacks
                    desc_elem = (
                        soup.select_one('.video-desc, .desc, .description, .content, '
                                        '.video-info-desc, .aweme-desc, .detail-desc')
                    )
                    description = desc_elem.get_text(strip=True) if desc_elem else ''

                    # Publish time - multiple selector fallbacks
                    publish_elem = (
                        soup.select_one('.publish-time, .video-time, .create-time, .time, '
                                        '.date, .video-publish-time, .aweme-time')
                    )
                    publish_time = publish_elem.get_text(strip=True) if publish_elem else ''

                    # Tags - extract all hashtags and topic links
                    tags = []
                    tag_elems = soup.select(
                        '.tag, .hash-tag, a[href*="/search/"], a[href*="/tag/"], '
                        '.topic, .hashtag, .video-tag, .at-text'
                    )
                    for tag_elem in tag_elems:
                        tag_text = tag_elem.get_text(strip=True)
                        if tag_text and tag_text not in tags:
                            tags.append(tag_text)

                    result = {
                        'video_id': video_id,
                        'title': title,
                        'url': video_url,
                        'author': author,
                        'like_count': like_count,
                        'comment_count': comment_count,
                        'collect_count': collect_count,
                        'play_count': play_count,
                        'description': description,
                        'publish_time': publish_time,
                        'tags': tags,
                        'keyword': keyword_or_url,
                        'platform': 'douyin',
                    }

                    self._save_result('douyin', keyword_or_url, result)
                    results.append(result)
                except Exception as e:
                    print(f"[Douyin] Error crawling video {video_url}: {e}")
                    continue

            print(f"[Douyin] Crawled {len(results) - previous_length} results for: {keyword_or_url}")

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
                # Search by keyword - first crawl search page to get video list
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://www.kuaishou.com/search/video?searchKey={encoded_keyword}"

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

                    print(f"[Kuaishou] Found {len(video_urls)} videos for keyword: {keyword_or_url}")
                except Exception as e:
                    print(f"[Kuaishou] Error parsing search page: {e}")
                    continue

            # Second-level crawling: fetch each individual video page
            previous_length = len(results)

            for video_url in video_urls:
                try:
                    # Get fresh cookie for each video
                    video_cookie = self._get_next_cookie()

                    # Fetch individual video page
                    html = await self._fetch_page(video_url, cookie=video_cookie)
                    if not html:
                        continue

                    soup = BeautifulSoup(html, 'lxml')

                    # Extract video_id - handle multiple URL patterns
                    video_id = None
                    if '/short-video/' in video_url:
                        video_id = video_url.split('/short-video/')[-1].split('?')[0]
                    elif '/photo/' in video_url:
                        video_id = video_url.split('/photo/')[-1].split('?')[0]
                    elif '/video/' in video_url:
                        video_id = video_url.split('/video/')[-1].split('?')[0]

                    # Title - multiple selector fallbacks (Kuaishou changes classes frequently)
                    title_elem = (
                        soup.select_one('.video-title, .detail-title, .content-title, h1, .title, '
                                        '.video-info-title, .work-title, .caption-title, '
                                        '.video-desc-title, .player-title')
                    )
                    title = title_elem.get_text(strip=True) if title_elem else ''

                    # Author - multiple selector fallbacks
                    author_elem = (
                        soup.select_one('.author-name, .nickname, .user-name, .username, '
                                        '.video-author-name, .work-author-name, .user-nickname, '
                                        '.author-info-name, .profile-name')
                    )
                    author = author_elem.get_text(strip=True) if author_elem else ''

                    # Like count - multiple selector fallbacks
                    like_elem = (
                        soup.select_one('.like-count, .digg-count, .count, .video-like span, '
                                        '.like-wrapper span, .praise-text, .like-num, '
                                        '.interact-item:first-child span, .action-left span:first-child, '
                                        '.like-count-text, .btn-like .count, .like-number')
                    )
                    like_count = like_elem.get_text(strip=True) if like_elem else ''

                    # Comment count - multiple selector fallbacks
                    comment_elem = (
                        soup.select_one('.comment-count, .video-comment span, .comment-wrapper span, '
                                        '.comment-text, .comment-num, .interact-item:nth-child(2) span, '
                                        '.action-left span:nth-child(2), .comment-count-text, '
                                        '.btn-comment .count, .comment-number')
                    )
                    comment_count = comment_elem.get_text(strip=True) if comment_elem else ''

                    # Play count - multiple selector fallbacks
                    play_elem = (
                        soup.select_one('.play-count, .view-count, .watch-count, .video-play span, '
                                        '.play-text, .play-num, .play-info span, .video-view-count, '
                                        '.view-number, .browse-count, .play-count-text')
                    )
                    play_count = play_elem.get_text(strip=True) if play_elem else ''

                    # Collect count - multiple selector fallbacks
                    collect_elem = (
                        soup.select_one('.collect-count, .collect-count-num, .collect span, '
                                        '.collect-text, .interaction-collect-count, '
                                        '[data-e2y="collect"] span, .stat-collect')
                    )
                    collect_count = collect_elem.get_text(strip=True) if collect_elem else ''

                    # Description - multiple selector fallbacks
                    desc_elem = (
                        soup.select_one('.video-desc, .desc, .description, .content, '
                                        '.video-info-desc, .work-desc, .detail-desc, '
                                        '.video-caption, .caption-text')
                    )
                    description = desc_elem.get_text(strip=True) if desc_elem else ''

                    # Publish time - multiple selector fallbacks
                    publish_elem = (
                        soup.select_one('.publish-time, .video-time, .create-time, .time, '
                                        '.date, .video-publish-time, .work-time, '
                                        '.publish-date, .upload-time')
                    )
                    publish_time = publish_elem.get_text(strip=True) if publish_elem else ''

                    # Tags - extract all hashtags and topic links
                    tags = []
                    tag_elems = soup.select(
                        '.tag, .hash-tag, a[href*="/search/"], a[href*="/tag/"], a[href*="/topic/"], '
                        '.topic, .hashtag, .video-tag, .at-text, .tag-item'
                    )
                    for tag_elem in tag_elems:
                        tag_text = tag_elem.get_text(strip=True)
                        if tag_text and tag_text not in tags:
                            tags.append(tag_text)

                    result = {
                        'video_id': video_id,
                        'title': title,
                        'url': video_url,
                        'author': author,
                        'like_count': like_count,
                        'comment_count': comment_count,
                        'collect_count': collect_count,
                        'play_count': play_count,
                        'description': description,
                        'publish_time': publish_time,
                        'tags': tags,
                        'keyword': keyword_or_url,
                        'platform': 'kuaishou',
                    }

                    self._save_result('kuaishou', keyword_or_url, result)
                    results.append(result)
                except Exception as e:
                    print(f"[Kuaishou] Error crawling video {video_url}: {e}")
                    continue

            print(f"[Kuaishou] Crawled {len(results) - previous_length} results for: {keyword_or_url}")

        return results

    async def crawl_taobao(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Taobao products.

        Taobao has very strict anti-scraping measures. Requires cookies and
        uses heavily obfuscated dynamic CSS classes that change frequently.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct product URL - crawl as single item
                product_urls = [keyword_or_url]
            else:
                # Search by keyword - first crawl search page to get product list
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://s.taobao.com/search?q={encoded_keyword}"

                html = await self._fetch_page(url, cookie=search_cookie)
                if not html:
                    continue

                try:
                    soup = BeautifulSoup(html, 'lxml')
                    # Extract all product URLs from search page
                    # Taobao uses various patterns - try multiple selectors
                    product_links = soup.select('a[href*="item.taobao.com"], a[href*="/item.htm"], a[href*="detail.tmall.com"]')
                    product_urls = []

                    for link in product_links:
                        href = link.get('href')
                        if href and not href.startswith('http'):
                            product_url = 'https:' + href if href.startswith('//') else 'https://item.taobao.com' + href
                        elif href:
                            product_url = href
                        else:
                            continue

                        if product_url not in product_urls:
                            product_urls.append(product_url)

                    print(f"[Taobao] Found {len(product_urls)} products for keyword: {keyword_or_url}")
                except Exception as e:
                    print(f"[Taobao] Error parsing search page: {e}")
                    continue

            # Second-level crawling: fetch each individual product page
            previous_length = len(results)

            for product_url in product_urls:
                try:
                    # Get fresh cookie for each product (Taobao invalidates quickly)
                    product_cookie = self._get_next_cookie()

                    # Fetch individual product page
                    html = await self._fetch_page(product_url, cookie=product_cookie)
                    if not html:
                        continue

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

                    result = {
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

                    self._save_result('taobao', keyword_or_url, result)
                    results.append(result)
                except Exception as e:
                    print(f"[Taobao] Error crawling product {product_url}: {e}")
                    continue

            print(f"[Taobao] Crawled {len(results) - previous_length} results for: {keyword_or_url}")

        return results

    async def crawl_jd(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl JD products.

        JD uses dynamic rendering and frequently changes CSS class names.
        Requires cookies for full access to product details and search results.
        """
        results = []

        for keyword_or_url in urls_or_keywords:
            if keyword_or_url.startswith('http'):
                # Direct product URL - crawl as single item
                product_urls = [keyword_or_url]
            else:
                # Search by keyword - first crawl search page to get product list
                search_cookie = self._get_next_cookie()
                encoded_keyword = quote(keyword_or_url)
                url = f"https://search.jd.com/Search?keyword={encoded_keyword}"

                html = await self._fetch_page(url, cookie=search_cookie)
                if not html:
                    continue

                try:
                    soup = BeautifulSoup(html, 'lxml')
                    # Extract all product URLs from search page
                    # JD uses various patterns - try multiple selectors
                    product_links = soup.select('.gl-item a[href*="item.jd.com"], .p-img a[href*="item.jd.com"]')
                    product_urls = []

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

                    print(f"[JD] Found {len(product_urls)} products for keyword: {keyword_or_url}")
                except Exception as e:
                    print(f"[JD] Error parsing search page: {e}")
                    continue

            # Second-level crawling: fetch each individual product page
            previous_length = len(results)

            for product_url in product_urls:
                try:
                    # Get fresh cookie for each product
                    product_cookie = self._get_next_cookie()

                    # Fetch individual product page
                    html = await self._fetch_page(product_url, cookie=product_cookie)
                    if not html:
                        continue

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

                    result = {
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

                    self._save_result('jd', keyword_or_url, result)
                    results.append(result)
                except Exception as e:
                    print(f"[JD] Error crawling product {product_url}: {e}")
                    continue

            print(f"[JD] Crawled {len(results) - previous_length} results for: {keyword_or_url}")

        return results

    async def crawl_bilibili(self, urls_or_keywords: List[str]) -> List[Dict]:
        """Crawl Bilibili by keywords or URLs.

        Uses Bilibili public search API for better results when searching by keyword.
        """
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
                    print(f"[Bilibili] Crawled video: {title}")
                except Exception as e:
                    print(f"[Bilibili] Error parsing video page: {e}")
            else:
                # Use Bilibili API for search - much better results than web scraping
                encoded_keyword = quote(keyword_or_url)
                api_url = f"https://api.bilibili.com/x/web-interface/search/all?keyword={encoded_keyword}&page=1"
                html = await self._fetch_page(api_url)
                if not html:
                    continue

                try:
                    data = json.loads(html)
                    if data.get('code') != 0:
                        print(f"[Bilibili] API error: {data.get('message')}")
                        continue

                    videos = data.get('data', {}).get('result', {}).get('video', [])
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
                            print(f"[Bilibili] Error parsing API result: {e}")
                            continue

                    print(f"[Bilibili] Crawled {len(results) - previous_length} results for keyword: {keyword_or_url}")
                except Exception as e:
                    print(f"[Bilibili] Error parsing API response: {e}")
                    continue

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
