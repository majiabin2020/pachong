"""Bilibili crawler - uses WBI-signed public search API with pagination."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from typing import List, Dict, Optional
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform

logger = logging.getLogger("pachong.bilibili")


class BilibiliPlatform(BasePlatform):
    name = "bilibili"
    needs_cookie = False
    max_concurrent = 10

    url_selectors = ['a[href*="/video/"]']
    url_match_pattern = "/video/"

    # Pagination settings
    default_page_size = 42
    max_pages = 5  # Maximum number of pages to fetch

    # WBI mixin key character reorder table
    _MIXIN_KEY_ENC_TAB = [
        46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
        27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
        37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
        22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
    ]

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._wbi_keys: Optional[tuple] = None
        self._wbi_keys_ts: float = 0.0

    def build_search_url(self, keyword: str) -> str:
        """Build search URL. Bilibili uses API-based search, returns empty."""
        return ""

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Bilibili video page into result dict."""
        soup = BeautifulSoup(html, "lxml")
        fields = self._parse_fields(
            soup,
            [
                ("title", "h1.video-title, .tit"),
                ("description", ".desc-info, #v_desc, .video-desc"),
                ("author", ".up-name, .username, .name"),
                ("view_count", ".view-text, .play-info .play, #view_count"),
                ("like_count", ".like, .video-like .info-text, #like_count"),
            ],
        )

        return {
            "url": url,
            "keyword": url,
            "platform": self.name,
            **fields,
        }

    def _md5(self, text: str) -> str:
        """Compute MD5 hex digest of text."""
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    async def _get_wbi_keys(self) -> Optional[tuple]:
        """Get WBI signing keys from Bilibili nav endpoint."""
        if self._wbi_keys is not None and (time.time() - self._wbi_keys_ts) < 3600:
            return self._wbi_keys

        try:
            nav_url = "https://api.bilibili.com/x/web-interface/nav"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "https://www.bilibili.com/",
            }
            response = await asyncio.to_thread(
                requests.get, nav_url, headers=headers, timeout=10
            )
            nav_data = response.json()
            wbi_img = nav_data.get("data", {}).get("wbi_img", {})
            img_url = wbi_img.get("img_url", "")
            sub_url = wbi_img.get("sub_url", "")

            if img_url and sub_url:
                img_key = img_url.split("/")[-1].split(".")[0]
                sub_key = sub_url.split("/")[-1].split(".")[0]
                self._wbi_keys = (img_key, sub_key)
                self._wbi_keys_ts = time.time()
                logger.info("[Bilibili] Got WBI keys successfully")
            else:
                self._wbi_keys = None
                logger.warning("[Bilibili] Failed to get WBI keys")
        except Exception as e:
            logger.warning("[Bilibili] Error getting WBI keys: %s", e)
            self._wbi_keys = None

        return self._wbi_keys

    def _get_mixin_key(self, img_key: str, sub_key: str) -> str:
        """Derive mixin key from img_key and sub_key using reorder table.

        Concatenates the two raw keys, then reorders characters according
        to _MIXIN_KEY_ENC_TAB and returns the first 32 characters.
        """
        raw = img_key + sub_key
        # Ensure raw string is long enough for the reorder table
        if len(raw) < max(self._MIXIN_KEY_ENC_TAB) + 1:
            # Pad with repeated characters if too short
            raw = (raw * ((max(self._MIXIN_KEY_ENC_TAB) // len(raw)) + 2))[:max(self._MIXIN_KEY_ENC_TAB) + 1]
        return "".join(raw[i] for i in self._MIXIN_KEY_ENC_TAB)[:32]

    def _sign_params(self, params: dict, wbi_keys: tuple) -> dict:
        """Add WBI signature to API parameters using mixin key table."""
        img_key, sub_key = wbi_keys
        mixin_key = self._get_mixin_key(img_key, sub_key)
        params["wts"] = str(int(time.time()))
        sorted_params = sorted(params.items(), key=lambda x: x[0])
        query_str = "&".join(["%s=%s" % (k, v) for k, v in sorted_params])
        params["w_rid"] = self._md5(query_str + mixin_key)
        return params

    def _parse_api_results(self, data: dict, keyword: str) -> int:
        """Parse Bilibili API response and save results. Returns video count."""
        if data.get("code") != 0:
            logger.warning(
                "[Bilibili] API error: %s (code: %s)",
                data.get("message"),
                data.get("code"),
            )
            return 0

        result_list = data.get("data", {}).get("result", [])
        videos = []
        for block in result_list:
            if block.get("result_type") == "video":
                videos = block.get("data", [])
                break
        if not videos:
            videos = [item for item in result_list if item.get("bvid")]

        for video in videos:
            result = {
                "aid": video.get("aid"),
                "bvid": video.get("bvid"),
                "title": video.get("title", ""),
                "description": video.get("description", ""),
                "author": video.get("author", ""),
                "mid": video.get("mid"),
                "play": video.get("play"),
                "video_review": video.get("video_review"),
                "duration": video.get("duration", ""),
                "pubdate": video.get("pubdate", ""),
                "url": "https://www.bilibili.com/video/%s" % video.get("bvid", ""),
                "pic": video.get("pic", ""),
                "keyword": keyword,
                "platform": self.name,
            }
            self.output.save_result(self.name, keyword, result)
            self._results.append(result)

        return len(videos)

    async def _fetch_page(
        self, keyword: str, page: int, wbi_keys: Optional[tuple]
    ) -> int:
        """Fetch a single page of search results. Returns number of videos found."""
        encoded_keyword = quote(keyword)
        params = {
            "keyword": encoded_keyword,
            "page": page,
            "page_size": self.default_page_size,
            "search_type": "video",
            "order": "totalrank",
        }

        if wbi_keys:
            params = self._sign_params(params, wbi_keys)

        api_url = "https://api.bilibili.com/x/web-interface/wbi/search/all/v2"
        api_url += "?" + "&".join(["%s=%s" % (k, v) for k, v in params.items()])

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://search.bilibili.com/",
            "Origin": "https://search.bilibili.com",
        }

        try:
            response = await asyncio.to_thread(
                requests.get, api_url, headers=headers, timeout=15
            )
            return self._parse_api_results(response.json(), keyword)
        except Exception as e:
            logger.warning("[Bilibili] API fetch error on page %d: %s", page, e)
            return 0

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: use Bilibili WBI-signed API with pagination.

        Fetches multiple pages of results up to max_pages or max_results.
        """
        wbi_keys = await self._get_wbi_keys()

        total_results = 0
        max_pages = min(
            self.max_pages, (self.max_results // self.default_page_size) + 1
        )

        for page in range(1, max_pages + 1):
            await self.fetcher.random_delay("bilibili.com")

            count = await self._fetch_page(keyword, page, wbi_keys)

            if count == 0:
                logger.info("[Bilibili] No more results on page %d", page)
                break

            total_results += count
            logger.info(
                "[Bilibili] Page %d: got %d results (total: %d)",
                page,
                count,
                total_results,
            )

            # Check if we've reached the max results limit
            if total_results >= self.max_results:
                logger.info(
                    "[Bilibili] Reached max results limit (%d)", self.max_results
                )
                break

            # Small delay between pages
            if page < max_pages:
                await asyncio.sleep(1)

        logger.info("[Bilibili] Got %d total results for: %s", total_results, keyword)

        # Results are already saved by _parse_api_results
        return []

    async def crawl(self, keywords_or_urls: List[str]) -> List[Dict]:
        """Override crawl to handle direct video URLs separately."""
        results = []
        initial_count = len(self._results)

        for item in keywords_or_urls:
            if item.startswith("http"):
                # Direct video page
                proxy = self.proxy_pool.get_proxy(self._domain)
                html = await self._static_fetch_html(item, proxy=proxy)
                if html:
                    result = self.parse_detail(item, html)
                    result["url"] = item
                    self.output.save_result(self.name, item, result)
                    results.append(result)
            else:
                # API search with pagination - extract_ids_from_search saves directly
                search_url = self.build_search_url(item)
                await self.extract_ids_from_search(item, search_url)

        # Collect results saved by extract_ids_from_search into self._results
        new_results = self._results[initial_count:]
        results.extend(new_results)
        return results
