"""Xiaohongshu crawler - multi-strategy (API -> XHR -> scroll -> regex -> DOM)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, List, Dict, Optional
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup
from scrapling import StealthyFetcher

from pachong.config import MOBILE_USER_AGENT
from pachong.platforms.base import BasePlatform
from pachong.scroll import scroll_and_extract_ids
from pachong.utils import extract_tags

logger = logging.getLogger("pachong.xiaohongshu")

_NOTE_URL_TEMPLATE = "https://www.xiaohongshu.com/discovery/item/%s"


class XiaohongshuPlatform(BasePlatform):
    name = "xiaohongshu"
    needs_cookie = True
    max_concurrent = 8
    base_url = "https://www.xiaohongshu.com"

    id_patterns = [
        re.compile(r'note[_-]?[iI][dD]["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})'),
        re.compile(r'noteId["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})'),
        re.compile(r'note_id["\']?\s*[:=]\s*["\']?([0-9a-zA-Z]{6,})'),
        re.compile(r'"firstNoteId"\s*:\s*"([0-9a-zA-Z]{6,})"'),
        re.compile(r"/discovery/item/([0-9a-zA-Z]+)"),
        re.compile(r"/note/([0-9a-zA-Z]+)"),
        re.compile(r"/explore/([0-9a-zA-Z]+)"),
        re.compile(r"item\/([0-9a-zA-Z]+)"),
        re.compile(r"([0-9a-f]{24})"),
    ]

    def build_search_url(self, keyword: str) -> str:
        """Build Xiaohongshu search URL."""
        return "https://www.xiaohongshu.com/search_result?keyword=%s&type=51" % quote(
            keyword
        )

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Xiaohongshu note page into result dict."""
        soup = BeautifulSoup(html, "lxml")
        note_id = self._extract_id_from_url(url, "/note/")

        fields = self._parse_fields(
            soup,
            [
                (
                    "title",
                    ".title, .note-title, h1, .content-title, .note-content-title",
                ),
                (
                    "author",
                    ".nickname, .user-name, .author-name, .username, .user-nickname",
                ),
                (
                    "likes",
                    ".like-count, .liked, .like, .interact-like span, .like-wrapper span",
                ),
                (
                    "collects",
                    ".collect-count, .collected, .collect, .interact-collect span, .collect-wrapper span",
                ),
                (
                    "comments",
                    ".comment-count, .comment, .interact-comment span, .comment-wrapper span",
                ),
                (
                    "publish_time",
                    ".publish-time, .time, .note-time, .date, .create-time",
                ),
                (
                    "content",
                    ".content, .note-content, .desc, .description, .note-desc, .detail-desc",
                ),
            ],
        )
        tags = extract_tags(
            soup, '.tag, .hash-tag, a[href*="/search_result?keyword="], .topic'
        )

        return {
            "note_id": note_id,
            "url": url,
            "tags": tags,
            "keyword": url,
            "platform": self.name,
            **fields,
        }

    @staticmethod
    def _find_items_in_json(data: dict) -> list:
        """Locate the items list in a JSON API/XHR response."""
        d = data.get("data", {})
        for key in ("notes", "items"):
            if isinstance(d, dict) and key in d:
                return d[key]
        if isinstance(d, list):
            return d
        return data.get("items", [])

    _NOTE_ID_KEYS = ("note_id", "noteId", "id")

    @classmethod
    def _get_note_id(cls, item: Any) -> Optional[str]:
        """Extract a single note ID from an item (str or dict)."""
        if isinstance(item, str):
            return item
        if isinstance(item, dict):
            for key in cls._NOTE_ID_KEYS:
                if item.get(key):
                    return item[key]
            model = item.get("model") or {}
            for key in cls._NOTE_ID_KEYS:
                if model.get(key):
                    return model[key]
        return None

    @classmethod
    def _extract_note_ids_from_json(cls, data: dict) -> List[str]:
        """Extract note IDs from a JSON API/XHR response."""
        return [
            nid
            for item in cls._find_items_in_json(data)
            if (nid := cls._get_note_id(item))
        ]

    async def _try_api(self, keyword: str) -> List[str]:
        """Try direct API endpoints to get note IDs."""
        encoded_keyword = quote(keyword)
        api_endpoints = [
            "https://www.xiaohongshu.com/api/sns/v1/search/notes_by_keyword?keyword=%s&page=1&page_size=50&sort=general"
            % encoded_keyword,
            "https://www.xiaohongshu.com/api/sns/web/v1/search/notes?keyword=%s&page=1&page_size=50"
            % encoded_keyword,
        ]

        search_url = self.build_search_url(keyword)
        note_urls: List[str] = []

        for api_url in api_endpoints:
            try:
                proxy = self.proxy_pool.get_proxy(self._domain)
                headers = {
                    "User-Agent": MOBILE_USER_AGENT,
                    "Accept": "application/json, text/plain, */*",
                    "Origin": "https://www.xiaohongshu.com",
                    "Referer": search_url,
                }
                proxy_dict = {"http": proxy, "https": proxy} if proxy else None
                resp = await asyncio.to_thread(
                    requests.get,
                    api_url,
                    headers=headers,
                    proxies=proxy_dict,
                    timeout=30,
                )

                if resp.status_code == 200:
                    for nid in self._extract_note_ids_from_json(resp.json()):
                        url = _NOTE_URL_TEMPLATE % nid
                        if url not in note_urls:
                            note_urls.append(url)
                    if note_urls:
                        logger.info(
                            "[Xiaohongshu] Got %d notes from API", len(note_urls)
                        )
                        break
            except Exception as e:
                logger.error("[Xiaohongshu] API failed: %s", e)

        return note_urls

    async def _extract_notes_from_js(self, page: Any) -> List[str]:
        """Extract note IDs via JavaScript DOM traversal."""
        js_code = """
        function extractNoteIds() {
            var noteIds = [];
            document.querySelectorAll('a').forEach(function(a) {
                var href = a.getAttribute('href');
                if (href && (href.includes('/discovery/item/') || href.includes('/note/'))) {
                    var match = href.match(/\\/?(item|note)\\/([0-9a-zA-Z]+)/);
                    if (match && match[2] && match[2].length >= 6) {
                        if (!noteIds.includes(match[2])) noteIds.push(match[2]);
                    }
                }
            });
            document.querySelectorAll('script').forEach(function(script) {
                var text = script.textContent;
                var regex = /note[_-]?[iI][dD]["']?\\\\s*[:=]\\s*["']?([0-9a-zA-Z]{6,})/g;
                var match;
                while ((match = regex.exec(text)) !== null) {
                    if (match[1] && !noteIds.includes(match[1])) noteIds.push(match[1]);
                }
            });
            return JSON.stringify(noteIds);
        }
        return extractNoteIds();
        """
        note_ids = json.loads(await page.evaluate(js_code))
        return [_NOTE_URL_TEMPLATE % nid for nid in note_ids if len(nid) >= 6]

    def _extract_notes_from_xhr(self, captured: Any) -> List[str]:
        """Extract note IDs from captured XHR responses."""
        note_urls: List[str] = []
        for item in captured:
            req_url = getattr(item, "url", "")
            if "search" not in req_url and "notes" not in req_url:
                continue
            body = getattr(item, "text", "")
            if not body:
                continue
            try:
                for nid in self._extract_note_ids_from_json(json.loads(body)):
                    url = _NOTE_URL_TEMPLATE % nid
                    if url not in note_urls:
                        note_urls.append(url)
            except Exception:
                logger.debug("[Xiaohongshu] XHR item parse error")
        return note_urls

    def _extract_notes_from_state(
        self, html: str, existing_ids: List[str]
    ) -> List[str]:
        """Extract note IDs from __INITIAL_STATE__ in HTML."""
        state_match = re.search(
            r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\});?\s*</script>", html
        )
        if not state_match:
            return []
        try:
            state = json.loads(state_match.group(1))
            existing = set(existing_ids)
            return self._parse_state_ids(state, existing)
        except Exception:
            logger.debug("[Xiaohongshu] __INITIAL_STATE__ parse error")
            return []

    @staticmethod
    def _parse_state_ids(state: dict, existing: set) -> List[str]:
        """Extract note IDs from parsed __INITIAL_STATE__ data."""
        _FEED_KEYS = ("noteId", "note_id", "id")

        search = state.get("search", {})
        if isinstance(search, dict) and "feeds" in search:
            results = []
            for feed in search["feeds"]:
                nid = next((feed[k] for k in _FEED_KEYS if feed.get(k)), None)
                if nid and str(nid) not in existing:
                    results.append(str(nid))
            return results

        note = state.get("note", {})
        if isinstance(note, dict) and "noteDetailMap" in note:
            return [
                nid
                for nid in note["noteDetailMap"]
                if len(nid) >= 6 and nid not in existing
            ]
        return []

    @staticmethod
    def _find_captured_xhr(full_response: Any) -> Optional[list]:
        """Find captured XHR responses from any supported attribute."""
        for attr in (
            "captured_xhr",
            "captured_requests",
            "captured_responses",
            "network_log",
        ):
            captured = getattr(full_response, attr, None)
            if captured:
                return captured
        return None

    async def _try_xhr_capture(
        self, keyword: str, search_url: str, cookie: Optional[str]
    ) -> List[str]:
        """Try browser rendering with XHR capture."""
        proxy = self.proxy_pool.get_proxy(self._domain)

        try:
            logger.info("[Xiaohongshu] Loading page and capturing XHR...")
            headers = {"User-Agent": MOBILE_USER_AGENT}
            if cookie:
                headers["Cookie"] = cookie

            full_response = await StealthyFetcher.async_fetch(
                search_url,
                proxy=proxy,
                headless=True,
                headers=headers,
                wait_for_selector="#app .search-list, #app .feed-container, .search-result, .feed-container, .note-item, .search-items",
                wait_for_timeout=90000,
                capture_xhr=".*",
                scroll_to_bottom=True,
                scroll_delay=2000,
                timeout=120000,
                executable_path=self.chrome_path,
            )
            return await self._extract_notes_from_response(full_response)

        except Exception as e:
            logger.warning("[Xiaohongshu] XHR capture failed: %s", e)
            return []

    async def _extract_notes_from_response(self, full_response: Any) -> List[str]:
        """Try JS, XHR, and scroll strategies to extract note IDs."""
        # Strategy A: JS DOM extraction
        page = getattr(full_response, "page", None)
        if page:
            try:
                note_urls = await self._extract_notes_from_js(page)
                if note_urls:
                    logger.info(
                        "[Xiaohongshu] Extracted %d notes via JavaScript",
                        len(note_urls),
                    )
                    return note_urls
            except Exception as e:
                logger.error("[Xiaohongshu] JS extraction failed: %s", e)

        # Strategy B: Captured XHR responses
        captured = self._find_captured_xhr(full_response)
        if captured:
            logger.info("[Xiaohongshu] Found %d captured XHR responses", len(captured))
            note_urls = self._extract_notes_from_xhr(captured)
            if note_urls:
                return note_urls

        # Strategy C: Scroll + regex + __INITIAL_STATE__
        raw_ids = await scroll_and_extract_ids(
            full_response,
            self.id_patterns,
            platform_label="Xiaohongshu",
            max_scroll_passes=self.max_scroll_passes,
            scroll_delay=self.scroll_delay,
            target_count=self.scroll_target_count,
            debug_html_path="debug_xiaohongshu_rendered_full.html"
            if self.debug
            else None,
            debug=self.debug,
        )
        html = await self._get_page_content(full_response)
        raw_ids.extend(self._extract_notes_from_state(html, raw_ids))
        return [
            _NOTE_URL_TEMPLATE % nid
            for nid in raw_ids[: self.max_results]
            if len(str(nid)) >= 6
        ]

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: multi-strategy extraction (API -> XHR -> scroll -> regex -> DOM)."""
        cookie = self.cookie_pool.get_next()

        # Strategy 1: Direct API
        note_urls = await self._try_api(keyword)

        # Strategy 2: Browser rendering with XHR capture
        if not note_urls and self.use_stealth:
            note_urls = await self._try_xhr_capture(keyword, search_url, cookie)

        # Strategy 3: Static fetch + regex fallback
        if not note_urls:
            proxy = self.proxy_pool.get_proxy(self._domain)
            html = await self._static_fetch_html(search_url, proxy=proxy, cookie=cookie)
            if html:
                raw_ids = self._extract_ids_by_patterns(html, lambda x: len(x) >= 6)
                regex_urls = [_NOTE_URL_TEMPLATE % nid for nid in raw_ids]

                if regex_urls:
                    note_urls.extend(regex_urls)
                else:
                    # DOM fallback
                    note_urls = self._extract_urls_from_html(
                        html,
                        'a[href*="/discovery/item/"], a[href*="/note/"], a[href*="/item/"], a[href*="/explore/"]',
                        url_filter=lambda u: "discovery/item" in u or "/note/" in u,
                    )

        logger.info("[Xiaohongshu] Found %d notes for: %s", len(note_urls), keyword)
        return note_urls[: self.max_results]
