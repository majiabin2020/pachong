"""Weibo crawler - browser rendering with static fallback."""

from __future__ import annotations

import logging
from typing import List, Dict, Optional
from urllib.parse import quote

from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform
from pachong.utils import select_text, truncate_text

logger = logging.getLogger('pachong.weibo')


class WeiboPlatform(BasePlatform):
    name = 'weibo'
    needs_cookie = True
    max_concurrent = 8
    base_url = 'https://weibo.com'

    url_selectors = ['a[href*="/weibo/"]', 'a[href*="/status/"]', 'a[href*="/detail/"]']
    url_match_pattern = '/weibo/'

    def build_search_url(self, keyword: str) -> str:
        """Build Weibo search URL."""
        return 'https://s.weibo.com/weibo?q=%s' % quote(keyword)

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Weibo post page into result dict."""
        soup = BeautifulSoup(html, 'lxml')
        fields = self._parse_fields(soup, [
            ('author', '.nick-name, .WB_name, .user-name, .author-name'),
            ('publish_time', '.time, .WB_from, .publish-time, .post-time'),
            ('repost_count', '.reposts, .repost-count, .forward-count'),
            ('comment_count', '.comments, .comment-count'),
            ('like_count', '.likes, .like-count, .praise-count'),
        ])
        content = truncate_text(select_text(soup, '.weibo-text, .wb_text, .WB_text, .detail-text, .content'))

        return {
            'content': content,
            'url': url,
            'keyword': url,
            'platform': self.name,
            **fields,
        }

    def _parse_search_cards(self, html: str) -> List[str]:
        """Extract weibo URLs from search result cards."""
        soup = BeautifulSoup(html, 'lxml')
        urls: List[str] = []
        for card in soup.select('.card-wrap, .card, .m-item'):
            link_elem = card.select_one('a[href*="/weibo/"], a[href*="/status/"], a[href*="/detail/"]')
            if link_elem:
                url = self._resolve_url(link_elem.get('href', ''))
                if url and url not in urls:
                    urls.append(url)
        return urls

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: Weibo uses browser rendering with static fallback."""
        weibo_urls: List[str] = []
        cookie = self.cookie_pool.get_next()

        if self.use_stealth:
            try:
                logger.info("[Weibo] Loading search page for: %s", keyword)
                html = await self._browser_fetch(search_url, cookie=cookie)
                if html:
                    weibo_urls = self._parse_search_cards(html)
                logger.info("[Weibo] Found %d URLs", len(weibo_urls))
            except Exception as e:
                logger.info("[Weibo] Browser rendering failed: %s", e)

        # Fallback: static request
        if not weibo_urls:
            proxy = self.proxy_pool.get_proxy(self._domain)
            html = await self._static_fetch_html(search_url, proxy=proxy, cookie=cookie)
            if html:
                weibo_urls = self._extract_urls_from_html(html, ', '.join(self.url_selectors))

        return weibo_urls[:self.max_results]
