"""Zhihu crawler - static HTML with browser fallback."""

from __future__ import annotations

import logging
from typing import List, Dict, Optional
from urllib.parse import quote

from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform
from pachong.utils import select_text, truncate_text

logger = logging.getLogger('pachong.zhihu')


class ZhihuPlatform(BasePlatform):
    name = 'zhihu'
    needs_cookie = True  # Recommended, not strictly required
    max_concurrent = 10
    base_url = 'https://www.zhihu.com'

    url_selectors = ['a[href*="/question/"], a[href*="/p/"], a[href*="/answer/"]']
    url_match_pattern = '/question/'

    def build_search_url(self, keyword: str) -> str:
        """Build Zhihu search URL."""
        return 'https://www.zhihu.com/search?type=content&q=%s' % quote(keyword)

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Zhihu question/answer page into result dict."""
        soup = BeautifulSoup(html, 'lxml')
        fields = self._parse_fields(soup, [
            ('title', 'h1.QuestionHeader-title, h1, .Post-Title, .title'),
            ('author', '.AuthorInfo-name, .UserLink-link, .author, .user-name'),
            ('upvotes', '.VoteButton--up, .GoodJobButton, .vote-count, .upvote-count'),
            ('comment_count', '.CommentsV2-footer, .comment-count, .CommentBtn'),
        ])
        content_text = truncate_text(select_text(soup, '.RichContent-inner, .Post-RichTextContainer, .QuestionAnswer-content, .content'))

        return {
            'url': url,
            'content_preview': content_text,
            'keyword': url,
            'platform': self.name,
            **fields,
        }

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: Zhihu uses browser rendering with static fallback."""
        content_urls = []
        cookie = self.cookie_pool.get_next()

        if self.use_stealth:
            try:
                logger.info("[Zhihu] Loading search page for: %s", keyword)
                html = await self._browser_fetch(search_url, cookie=cookie)
                if html:
                    content_urls = self._extract_urls_from_html(html, ', '.join(self.url_selectors))
                logger.info("[Zhihu] Found %d content URLs", len(content_urls))
            except Exception as e:
                logger.info("[Zhihu] Browser rendering failed: %s", e)

        # Fallback: static request
        if not content_urls:
            proxy = self.proxy_pool.get_proxy(self._domain)
            html = await self._static_fetch_html(search_url, proxy=proxy, cookie=cookie)
            if html:
                content_urls = self._extract_urls_from_html(html, 'a[href*="/question/"], a[href*="/p/"]')

        return content_urls[:self.max_results]
