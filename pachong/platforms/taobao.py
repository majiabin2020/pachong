"""Taobao crawler - browser rendering + scroll + item ID extraction."""

from __future__ import annotations

import logging
import re
from typing import List, Dict, Optional, Set
from urllib.parse import quote

from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform
from pachong.utils import select_text, extract_image_urls, is_valid_numeric_id, extract_tags

logger = logging.getLogger('pachong.taobao')

def _taobao_id_filter(item_id: str) -> bool:
    """Validate Taobao product item ID (numeric, 10-15 digits)."""
    return is_valid_numeric_id(item_id, min_len=10, max_len=15)


class TaobaoPlatform(BasePlatform):
    name = 'taobao'
    needs_cookie = True
    max_concurrent = 8
    base_url = 'https://item.taobao.com'
    detail_url_template = 'https://item.taobao.com/item.htm?id=%s'
    _tmall_detail_template = 'https://detail.tmall.com/item.htm?id=%s'

    id_patterns = [
        re.compile(r'/item\.htm\?[^\'"]*id=(\d{10,15})'),
        re.compile(r'detail\.tmall\.com[^\'"]*id=(\d{10,15})'),
        re.compile(r'[?&]id=(\d{10,15})'),
        re.compile(r'["\']nid["\']?\s*[:=]\s*["\']?(\d{10,15})["\']?'),
        re.compile(r'["\']auctionNid["\']?\s*[:=]\s*["\']?(\d{10,15})["\']?'),
        re.compile(r'["\']itemId["\']?\s*[:=]\s*["\']?(\d{10,15})["\']?'),
    ]
    _generic_digit_pattern = re.compile(r'\b(\d{10,15})\b')

    def build_detail_url(self, item_id: str) -> str:
        """Build detail URL. Returns Taobao URL by default; override for Tmall if needed."""
        return self.detail_url_template % item_id

    def build_search_url(self, keyword: str) -> str:
        """Build Taobao search URL."""
        return 'https://s.taobao.com/search?q=%s' % quote(keyword)

    def id_filter(self, item_id: str) -> bool:
        """Validate Taobao product ID via module-level filter."""
        return _taobao_id_filter(item_id)

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse Taobao product page into result dict."""
        soup = BeautifulSoup(html, 'lxml')

        item_id = None
        id_match = re.search(r'[?&]id=(\d+)', url)
        if id_match:
            item_id = id_match.group(1)

        fields = self._parse_fields(soup, [
            ('title', '.tb-main-title, .ItemHeader--mainTitle, .item-title, h1, .title, .goods-title, .product-title, .tm-title, .detail-title, .main-title, .item-name'),
            ('price', '.tb-rmb-num, .tm-price, .price, .Price--priceText, .item-price, .goods-price, .product-price, .real-price, .sale-price, .price-now'),
            ('original_price', '.tb-promo-price, .origin-price, .original-price, .old-price, .line-through, .price-original, .tm-original-price, .reserve-price'),
            ('sales_count', '.tb-sell-count, .sell-count, .sales-count, .sold-count, .month-sales, .ItemHeader--salesCount, .sale-num, .deal-cnt, .sold-num'),
            ('comment_count', '.tb-rate-count, .rate-count, .comment-count, .review-count, .ItemHeader--commentCount, .rate-num, .tm-rate-count'),
            ('collect_count', '.tb-fav-count, .collect-count, .fav-count, .favorite-count, .mark-count, .J_CollectCount'),
            ('shop_name', '.tb-shop-name, .shop-name, .store-name, .ShopHeader--title, .shop-info-name, .tm-shop-name'),
            ('location', '.tb-location, .location, .item-location, .delivery-place, .ship-from, .region, .province-city, .area'),
        ])
        description_preview = select_text(soup, '.tb-item-desc, .item-desc, .description, .goods-desc, .product-desc, .detail-desc, .sub-title, .ItemHeader--subTitle')[:500]
        image_urls = extract_image_urls(soup, '.tb-gallery img, #J_ImgBooth, .item-gallery img, .goods-image img, .product-image img, .ItemGallery--img, .thumb img, .pic img, img[src*="alicdn.com"]')
        tags = extract_tags(soup, '.tb-categ, .category, .item-categ, .attr, .tags span, .item-tags, .property, .sku-name')

        return {
            'item_id': item_id,
            'description_preview': description_preview,
            'image_urls': image_urls,
            'tags': tags,
            'url': url,
            'keyword': url,
            'platform': self.name,
            'author_name': fields.get('shop_name', ''),
            **fields,
        }

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: Taobao needs browser rendering with scroll."""
        cookie = self.cookie_pool.get_next()
        proxy = self.proxy_pool.get_proxy('taobao.com')
        unique_ids: Set[str] = set()

        if self.use_stealth:
            try:
                logger.info("[Taobao] Loading page for: %s", keyword)
                full_response, raw_ids = await self._browser_fetch_and_scroll(
                    search_url, cookie=cookie, proxy=proxy,
                    scroll_delay=3000,
                    id_filter=_taobao_id_filter,
                )
                unique_ids.update(raw_ids)
                await self._extract_numeric_ids_fallback(
                    full_response, unique_ids, self._generic_digit_pattern, _taobao_id_filter,
                )
            except Exception as e:
                logger.info("[Taobao] Browser rendering failed: %s", e)

        # Fallback: static fetch
        if not unique_ids:
            html = await self._static_fetch_html(search_url, proxy=proxy, cookie=cookie)
            if html:
                unique_ids.update(self._extract_ids_by_patterns(html, _taobao_id_filter))

        product_urls = self._ids_to_urls(unique_ids)
        logger.info("[Taobao] Found %d products for: %s", len(product_urls), keyword)
        return product_urls
