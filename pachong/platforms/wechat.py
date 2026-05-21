"""WeChat Public Account crawler - URL-based, collection vs single article."""

from __future__ import annotations

import logging
from typing import List, Dict, Optional

from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform
from pachong.utils import truncate_text

logger = logging.getLogger('pachong.wechat')


class WechatPlatform(BasePlatform):
    name = 'wechat'
    needs_cookie = True
    max_concurrent = 5
    search_domain = 'mp.weixin.qq.com'

    def build_search_url(self, keyword: str) -> str:
        """Build search URL. WeChat uses direct URLs, returns empty."""
        return ''

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse WeChat article page into result dict."""
        soup = BeautifulSoup(html, 'lxml')
        rich_media = soup.select_one('.rich_media')
        if not rich_media:
            return None

        fields = self._parse_fields(rich_media, [
            ('title', '.rich_media_title'),
            ('author', '.rich_media_meta_text'),
            ('publish_date', '#post-date'),
        ])
        content = ''
        content_elem = rich_media.select_one('.rich_media_content')
        if content_elem:
            content = truncate_text(content_elem.get_text(strip=True))

        return {
            'url': url,
            'content_preview': content,
            'keyword': url,
            'platform': self.name,
            **fields,
        }

    def _extract_collection_urls(self, soup: BeautifulSoup) -> List[str]:
        """Extract article URLs from a WeChat collection page."""
        urls: List[str] = []
        for article in soup.select('.weui_media_box'):
            try:
                link_elem = article.select_one('a[href*="mp.weixin.qq.com/s/"]')
                if not link_elem:
                    continue
                link = link_elem.get('href', '')
                if link and not link.startswith('http'):
                    link = 'https://mp.weixin.qq.com' + link
                if link:
                    urls.append(link)
            except Exception as e:
                logger.info("[WeChat] Error parsing collection article: %s", e)
        return urls

    async def crawl(self, keywords_or_urls: List[str]) -> List[Dict]:
        """Override: WeChat takes direct URLs, supports collection pages."""
        results: List[Dict] = []
        article_urls: List[str] = []

        for url in keywords_or_urls:
            try:
                cookie = self.cookie_pool.get_next()
                proxy = self.proxy_pool.get_proxy(self._domain)
                html = await self._static_fetch_html(url, proxy=proxy, cookie=cookie)
                if not html:
                    continue

                soup = BeautifulSoup(html, 'lxml')
                collection_urls = self._extract_collection_urls(soup)
                if collection_urls:
                    article_urls.extend(collection_urls)
                else:
                    result = self.parse_detail(url, html)
                    if result:
                        self.output.save_result(self.name, url, result)
                        results.append(result)
            except Exception as e:
                logger.error("[WeChat] Error processing %s: %s", url, e)
                continue

        logger.info("[WeChat] Collected %d article URLs for concurrent fetching", len(article_urls))

        if article_urls:
            parsed = await self._fetch_details_concurrent(article_urls)
            for result in parsed:
                if result:
                    self.output.save_result(self.name, result['url'], result)
                    results.append(result)
            logger.info("[WeChat] Crawled %d detail articles", len(parsed))

        self._results.extend(results)
        return results
