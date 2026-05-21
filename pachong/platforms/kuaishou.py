"""Kuaishou crawler - browser rendering + scroll + photoId extraction."""

from __future__ import annotations

import logging
import re
from typing import Any, List, Dict, Optional, Set
from urllib.parse import quote

from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform
from pachong.utils import extract_tags

logger = logging.getLogger("pachong.kuaishou")

# JavaScript keywords to filter out false positives
_JS_KEYWORDS = {
    "addeventlistener",
    "removeeventlistener",
    "visibilitychange",
    "unhandledrejection",
    "beforeunload",
    "onreadystatechange",
    "getelementsbytagname",
    "insertadjacentelement",
    "getelementbyid",
}


class KuaishouPlatform(BasePlatform):
    name = "kuaishou"
    needs_cookie = True
    max_concurrent = 8
    base_url = "https://www.kuaishou.com"
    detail_url_template = "https://www.kuaishou.com/short-video/%s"

    id_patterns = [
        re.compile(r'photoId["\']?\s*[:=]\s*["\']?([0-9a-z]{15,20})["\']?'),
        re.compile(r'photo_id["\']?\s*[:=]\s*["\']?([0-9a-z]{15,20})["\']?'),
        re.compile(r'video_id["\']?\s*[:=]\s*["\']?([0-9a-z]{15,20})["\']?'),
        re.compile(r'["\']id["\']\s*:\s*["\']([0-9a-z]{15,20})["\']'),
        re.compile(r"/short-video/([0-9a-z]{15,20})"),
        re.compile(r"/photo/([0-9a-z]{15,20})"),
        re.compile(r':\s*["\']([0-9a-z]{15,20})["\'][,\}]'),
    ]

    url_selectors = ['a[href*="/short-video/"], a[href*="/photo/"], a[href*="/video/"]']
    url_match_pattern = "/short-video/"

    def build_search_url(self, keyword: str) -> str:
        """Build Kuaishou search URL."""
        return "https://www.kuaishou.com/search/video?searchKey=%s" % quote(keyword)

    def id_filter(self, item_id: str) -> bool:
        """Validate Kuaishou photo ID (alphanumeric 15-20 chars, mixed digits+letters)."""
        vid = item_id.lower()
        digit_count = sum(c.isdigit() for c in vid)
        letter_count = sum(c.isalpha() for c in vid)
        return (
            15 <= len(vid) <= 20
            and digit_count >= 2
            and letter_count >= 2
            and not vid.isdigit()
            and not vid.isalpha()
            and vid not in _JS_KEYWORDS
        )

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Kuaishou video page into result dict."""
        soup = BeautifulSoup(html, "lxml")
        video_id = (
            self._extract_id_from_url(url, "/short-video/")
            or self._extract_id_from_url(url, "/photo/")
            or self._extract_id_from_url(url, "/video/")
        )

        fields = self._parse_fields(
            soup,
            [
                (
                    "title",
                    ".video-title, .detail-title, .content-title, h1, .title, .video-info-title, .work-title, .caption-title",
                ),
                (
                    "author",
                    ".author-name, .nickname, .user-name, .username, .video-author-name, .work-author-name, .user-nickname",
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
                    "play_count",
                    ".play-count, .view-count, .watch-count, .video-play span, .play-text, .play-num",
                ),
                (
                    "collect_count",
                    ".collect-count, .collect-count-num, .collect span, .collect-text",
                ),
                (
                    "description",
                    ".video-desc, .desc, .description, .content, .video-info-desc, .work-desc, .detail-desc",
                ),
                (
                    "publish_time",
                    ".publish-time, .video-time, .create-time, .time, .date, .video-publish-time, .work-time",
                ),
            ],
        )
        tags = extract_tags(
            soup,
            '.tag, .hash-tag, a[href*="/search/"], a[href*="/tag/"], a[href*="/topic/"], .topic, .hashtag, .video-tag, .at-text',
        )

        return {
            "video_id": video_id,
            "url": url,
            "tags": tags,
            "keyword": url,
            "platform": self.name,
            **fields,
        }

    def _extract_from_xhr(self, full_response: Any, unique_ids: Set[str]) -> None:
        """Extract IDs from captured XHR responses."""
        captured = getattr(full_response, "captured_xhr", None)
        if not captured:
            return
        for req in captured:
            body_raw = getattr(req, "response_body", None)
            if not body_raw:
                continue
            try:
                body = (
                    body_raw.decode("utf-8", errors="ignore")
                    if isinstance(body_raw, bytes)
                    else str(body_raw)
                )
                unique_ids.update(self._extract_ids_by_patterns(body))
            except Exception:
                logger.debug("[Kuaishou] XHR body parse error")

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: Kuaishou needs browser rendering + XHR capture."""
        cookie = self.cookie_pool.get_next()
        proxy = self.proxy_pool.get_proxy("kuaishou.com")
        unique_ids: Set[str] = set()

        if self.use_stealth:
            try:
                logger.info("[Kuaishou] Loading page for: %s", keyword)
                full_response, raw_ids = await self._browser_fetch_and_scroll(
                    search_url,
                    cookie=cookie,
                    proxy=proxy,
                    scroll_delay=3000,
                )
                unique_ids.update(raw_ids)
                self._extract_from_xhr(full_response, unique_ids)
            except Exception as e:
                logger.warning("[Kuaishou] Browser rendering failed: %s", e)

        # Fallback: static fetch
        if not unique_ids:
            html = await self._static_fetch_html(search_url, proxy=proxy, cookie=cookie)
            if html:
                unique_ids.update(
                    self._extract_urls_from_html(html, ", ".join(self.url_selectors))
                )

        video_urls = self._ids_to_urls(unique_ids)
        logger.info("[Kuaishou] Extracted %d valid video ids", len(video_urls))
        return video_urls
