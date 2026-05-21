"""Baidu Tieba crawler - static HTML scraping, no cookie required."""

from __future__ import annotations

import logging
from typing import Dict, Optional

from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform
from pachong.utils import select_text, truncate_text

logger = logging.getLogger('pachong.tieba')


class TiebaPlatform(BasePlatform):
    name = 'tieba'
    needs_cookie = False
    max_concurrent = 15
    base_url = 'https://tieba.baidu.com'
    search_domain = 'tieba.baidu.com'

    url_selectors = ['.s_post .p_title a', 'a[href*="/p/"]', '.threadlist_title a']
    url_match_pattern = '/p/'

    def build_search_url(self, keyword: str) -> str:
        """Build Tieba search URL."""
        from urllib.parse import quote
        return 'https://tieba.baidu.com/f/search/res?ie=utf-8&qw=%s' % quote(keyword)

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Tieba post page into result dict."""
        soup = BeautifulSoup(html, 'lxml')
        fields = self._parse_fields(soup, [
            ('title', 'h1.core_title_txt, h3, .post_title, .title'),
            ('author', '.l_post_bright .d_name a, .p_author_name, .author, .user-name'),
            ('reply_count', '.l_reply_num .red, .reply-count, .thread-reply-num'),
            ('bar_name', '.card_title_fname, .forum-name, .bar-name'),
            ('publish_time', '.post-tail-wrap span:last-child, .post-time, .time, .l_post_bright .tail-info:last-child'),
        ])
        content = truncate_text(select_text(soup, '.d_post_content, .post_content, .content, .thread-topic-content'))

        return {
            'url': url,
            'content_preview': content,
            'keyword': url,
            'platform': self.name,
            **fields,
        }
