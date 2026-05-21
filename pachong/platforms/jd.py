"""JD crawler - browser rendering + scroll + skuId extraction."""

from __future__ import annotations

import logging
import re
from typing import List, Dict, Optional, Set
from urllib.parse import quote

from bs4 import BeautifulSoup

from pachong.platforms.base import BasePlatform
from pachong.utils import select_text, extract_image_urls, is_valid_numeric_id

logger = logging.getLogger('pachong.jd')

def _jd_id_filter(item_id: str) -> bool:
    """Validate JD product SKU ID (numeric, 10-12 digits)."""
    return is_valid_numeric_id(item_id, min_len=10, max_len=12)


class JDPlatform(BasePlatform):
    name = 'jd'
    needs_cookie = True
    max_concurrent = 8
    base_url = 'https://item.jd.com'
    detail_url_template = 'https://item.jd.com/%s.html'

    id_patterns = [
        re.compile(r'item\.jd\.com/(\d{10,12})'),
        re.compile(r'joybuy\.com/[^?]*-jd_(\d{10,12})\.html'),
        re.compile(r'["\']skuId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
        re.compile(r'["\']wareId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
        re.compile(r'["\']productId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
        re.compile(r'["\']itemId["\']?\s*[:=]\s*["\']?(\d{10,12})["\']?'),
        re.compile(r'/(\d{10,12})\.html'),
    ]
    _generic_digit_pattern = re.compile(r'\b(\d{10,12})\b')

    def build_search_url(self, keyword: str) -> str:
        """Build JD search URL."""
        return 'https://search.jd.com/Search?keyword=%s&enc=utf-8' % quote(keyword)

    def id_filter(self, item_id: str) -> bool:
        """Validate JD product ID via module-level filter."""
        return _jd_id_filter(item_id)

    def parse_detail(self, url: str, html: str) -> Optional[Dict]:
        """Parse JD product page into result dict."""
        soup = BeautifulSoup(html, 'lxml')

        item_id = None
        id_match = re.search(r'item\.jd\.com/(\d+)', url)
        if id_match:
            item_id = id_match.group(1)

        fields = self._parse_fields(soup, [
            ('title', '.sku-name, .itemInfo-name h1, .p-name, .product-title, .goods-title, .name, h1, .title, .item-title, .detail-title, .main-title, .product-name'),
            ('price', '.p-price .price, .price, .J_price, .p-price, .item-price, .goods-price, .product-price, .real-price, .sale-price, .price-now, .jd-price'),
            ('original_price', '.p-origin-price, .origin-price, .original-price, .old-price, .line-through, .price-original, .market-price, .msrp, .reference-price'),
            ('comments_count', '.comment-count, .comment-count a, .score-p, .review-count, .item-comment-count, .rate-count, .comment-num, .J_commentCount'),
            ('good_rate', '.good-rate, .percent-con, .rate, .positive-percent, .good-percent, .satisfaction, .rating-value, .goodrate'),
            ('sales_count', '.sell-count, .sales-count, .sold-count, .month-sales, .sale-num, .sold-num, .J_sellCount, .buy-num, .transaction-count'),
            ('shop_name', '.shop-name, .store-name, .seller-name, .ShopHeader--title, .nick, .shop-info-name, .jd-shop-name, .merchant-name, .store-info-name'),
            ('location', '.location, .item-location, .delivery-place, .ship-from, .region, .province-city, .area, .stock-address, .J_location'),
            ('brand', '.brand, .p-brand, .item-brand, .product-brand, .goods-brand, #brand, .brand-name, .J_brand'),
        ])
        description_preview = select_text(soup, '.item-desc, .description, .goods-desc, .product-desc, .detail-desc, .sub-title, .p-parameter, .parameter2')[:500]

        shop_id = None
        shop_elem = soup.select_one('a[href*="mall.jd.com"], a[href*="shop.jd.com"], div[data-shopid], div[data-venderid]')
        if shop_elem:
            shop_id = shop_elem.get('data-shopid') or shop_elem.get('data-venderid')
            if not shop_id:
                href = shop_elem.get('href', '')
                m = re.search(r'(?:shop|mall)\.jd\.com/(?:index|home)\.html\?shopId=(\d+)', href)
                if m:
                    shop_id = m.group(1)

        image_urls = extract_image_urls(soup, '.spec-items img, .preview-img img, #spec-img, .item-gallery img, .goods-image img, .product-image img, .thumb img, .pic img, img[src*="jd.com/img"], img[src*="360buyimg.com"]')

        return {
            'item_id': item_id,
            'shop_id': shop_id,
            'description_preview': description_preview,
            'image_urls': image_urls,
            'url': url,
            'keyword': url,
            'platform': self.name,
            **fields,
        }

    async def extract_ids_from_search(self, keyword: str, search_url: str) -> List[str]:
        """Override: JD needs browser rendering with scroll."""
        cookie = self.cookie_pool.get_next()
        proxy = self.proxy_pool.get_proxy('jd.com')
        unique_ids: Set[str] = set()

        if self.use_stealth:
            try:
                logger.info("[JD] Loading page for: %s", keyword)
                full_response, raw_ids = await self._browser_fetch_and_scroll(
                    search_url, cookie=cookie, proxy=proxy,
                    wait_for_timeout=30000,
                    scroll_delay=3000,
                    timeout=120000,
                    id_filter=_jd_id_filter,
                )
                unique_ids.update(raw_ids)
                await self._extract_numeric_ids_fallback(
                    full_response, unique_ids, self._generic_digit_pattern, _jd_id_filter,
                )
            except Exception as e:
                logger.info("[JD] Browser rendering failed: %s", e)

        # Fallback: static fetch + DOM extraction
        if not unique_ids:
            html = await self._static_fetch_html(search_url, proxy=proxy, cookie=cookie)
            if html:
                urls = self._extract_urls_from_html(
                    html, '.gl-item a[href*="item.jd.com"], .p-img a[href*="item.jd.com"]',
                    url_filter=lambda u: 'item.jd.com' in u,
                )
                unique_ids.update(urls)

        product_urls = self._ids_to_urls(unique_ids)
        logger.info("[JD] Found %d products for: %s", len(product_urls), keyword)
        return product_urls
