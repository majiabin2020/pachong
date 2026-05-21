"""Douyin crawler - browser rendering + scroll + video ID extraction."""

from __future__ import annotations

import logging
import re
from typing import List, Dict, Optional
from urllib.parse import quote

from bs4 import BeautifulSoup

from pachong.config import MOBILE_USER_AGENT
from pachong.platforms.base import BasePlatform
from pachong.utils import extract_tags

logger = logging.getLogger("pachong.douyin")


class DouyinPlatform(BasePlatform):
    name = "douyin"
    needs_cookie = True
    max_concurrent = 8
    base_url = "https://www.douyin.com"
    detail_url_template = "https://www.douyin.com/video/%s"

    id_patterns = [
        re.compile(r"/video/([0-9]+)"),
        re.compile(r"/note/([0-9]+)"),
        re.compile(r'video_id["\']?\s*[:=]\s*["\']?([0-9]+)'),
        re.compile(r'aweme_id["\']?\s*[:=]\s*["\']?([0-9]+)'),
        re.compile(r"\b([0-9]{10,})\b"),
    ]

    url_selectors = ['a[href*="/video/"], a[href*="/note/"]']
    url_match_pattern = "/video/"

    def build_search_url(self, keyword: str) -> str:
        """Build Douyin search URL."""
        return "https://www.douyin.com/search/%s" % quote(keyword)

    def id_filter(self, item_id: str) -> bool:
        """Validate Douyin video ID (numeric, 10+ digits)."""
        return item_id.isdigit() and len(item_id) >= 10

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Douyin video page into result dict."""
        soup = BeautifulSoup(html, "lxml")
        video_id = self._extract_id_from_url(
            url, "/video/"
        ) or self._extract_id_from_url(url, "/note/")

        fields = self._parse_fields(
            soup,
            [
                (
                    "title",
                    ".video-title, .detail-title, .content-title, h1, .title, .video-info-title, .aweme-title, .desc-title",
                ),
                (
                    "author",
                    ".author-name, .nickname, .user-name, .username, .video-author-name, .aweme-author-nickname, .author-info-name",
                ),
                (
                    "like_count",
                    ".like-count, .digg-count, .count, .video-like span, .like-wrapper span, .praise-text, .like-num",
                ),
                (
                    "comment_count",
                    ".comment-count, .video-comment span, .comment-wrapper span, .comment-text, .comment-num",
                ),
                (
                    "collect_count",
                    ".collect-count, .collect-wrapper span, .collect-text, .star-text, .collect-num",
                ),
                (
                    "play_count",
                    ".play-count, .view-count, .watch-count, .video-play span, .play-text, .play-num",
                ),
                (
                    "description",
                    ".video-desc, .desc, .description, .content, .video-info-desc, .aweme-desc, .detail-desc",
                ),
                (
                    "publish_time",
                    ".publish-time, .video-time, .create-time, .time, .date, .video-publish-time, .aweme-time",
                ),
            ],
        )
        tags = extract_tags(
            soup,
            '.tag, .hash-tag, a[href*="/search/"], a[href*="/tag/"], .topic, .hashtag, .video-tag, .at-text',
        )

        return {
            "video_id": video_id,
            "url": url,
            "tags": tags,
            "keyword": url,
            "platform": self.name,
            **fields,
        }

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: Douyin needs browser rendering with mobile UA."""
        cookie = self.cookie_pool.get_next()
        proxy = self.proxy_pool.get_proxy("douyin.com")
        ids = []

        if self.use_stealth:
            try:
                logger.info("[Douyin] Loading page for: %s", keyword)
                headers = {"User-Agent": MOBILE_USER_AGENT}
                if cookie:
                    headers["Cookie"] = cookie

                full_response, raw_ids = await self._browser_fetch_and_scroll(
                    search_url,
                    cookie=cookie,
                    proxy=proxy,
                    headers=headers,
                    wait_for_selector=".search-container, .search-result-list, .feed-item, .video-card",
                    wait_for_timeout=90000,
                    scroll_delay=2000,
                    timeout=120000,
                )
                ids = self._ids_to_urls(raw_ids)
                logger.info("[Douyin] Extracted %d unique video ids", len(ids))
            except Exception as e:
                logger.warning("[Douyin] Browser rendering failed: %s", e)

        # Fallback: static fetch
        if not ids:
            html = await self._static_fetch_html(search_url, proxy=proxy, cookie=cookie)
            if html:
                ids = self._extract_urls_from_html(html, ", ".join(self.url_selectors))

        return ids[: self.max_results]
