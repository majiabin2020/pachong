"""Data cleaning and normalization for crawled results.

This module provides comprehensive data cleaning functions including:
- Text cleaning (HTML tags, special characters, whitespace)
- Number/price normalization
- Date parsing and standardization
- Deduplication
- Data validation
- Content filtering
"""

from __future__ import annotations

import re
import hashlib
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Union
from urllib.parse import urlparse

logger = logging.getLogger("pachong.cleaner")

# Common Chinese number mappings
_CHINESE_NUMBERS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "百": 100,
    "千": 1000,
    "万": 10000,
    "亿": 100000000,
}

# HTML entity replacements
_HTML_ENTITIES = {
    "&amp;": "&",
    "&lt;": "<",
    "&gt;": ">",
    "&quot;": '"',
    "&#39;": "'",
    "&nbsp;": " ",
    "\xa0": " ",
    "\u200b": "",  # zero-width space
    "\u200c": "",  # zero-width non-joiner
    "\u200d": "",  # zero-width joiner
    "\ufeff": "",  # BOM
}

# Patterns for cleaning
_HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
_MULTI_SPACE_PATTERN = re.compile(r"\s+")
_URL_PATTERN = re.compile(r'https?://[^\s<>"]+|www\.[^\s<>"]+')
_EMAIL_PATTERN = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_PHONE_PATTERN = re.compile(r"\b1[3-9]\d{9}\b")
_ID_CARD_PATTERN = re.compile(r"\d{17}[\dXx]")

# Price patterns
_PRICE_PATTERNS = [
    re.compile(r"[¥￥]\s*(\d+\.?\d*)"),  # ¥123.45 or ￥123.45
    re.compile(r"(\d+\.?\d*)\s*元"),  # 123.45元
    re.compile(r"(\d+\.?\d*)"),  # plain number
]

# Date patterns
_DATE_PATTERNS = [
    (
        re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{1,2}):(\d{1,2})"),
        "%Y-%m-%d %H:%M:%S",
    ),
    (
        re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{1,2})"),
        "%Y-%m-%d %H:%M",
    ),
    (re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})"), "%Y-%m-%d"),
    (re.compile(r"(\d{4})/(\d{1,2})/(\d{1,2})"), "%Y/%m/%d"),
    (re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日"), "%Y年%m月%d日"),
    (re.compile(r"(\d{1,2})月(\d{1,2})日"), "%m月%d日"),
]

# Relative time patterns
_RELATIVE_TIME_PATTERNS = [
    (re.compile(r"(\d+)\s*秒前"), lambda m: int(m.group(1))),
    (re.compile(r"(\d+)\s*分钟前"), lambda m: int(m.group(1)) * 60),
    (re.compile(r"(\d+)\s*小时前"), lambda m: int(m.group(1)) * 3600),
    (re.compile(r"(\d+)\s*天前"), lambda m: int(m.group(1)) * 86400),
    (re.compile(r"(\d+)\s*周前"), lambda m: int(m.group(1)) * 604800),
    (re.compile(r"(\d+)\s*个月前"), lambda m: int(m.group(1)) * 2592000),
    (re.compile(r"昨天"), lambda m: 86400),
    (re.compile(r"前天"), lambda m: 172800),
    (re.compile(r"刚刚"), lambda m: 0),
]


class DataCleaner:
    """Comprehensive data cleaner for crawled results.

    Features:
    - Text cleaning and normalization
    - Price/number extraction and formatting
    - Date parsing (absolute and relative)
    - Sensitive data masking
    - Deduplication
    - Content filtering

    Usage:
        cleaner = DataCleaner()
        cleaned = cleaner.clean(raw_data)
    """

    def __init__(
        self,
        *,
        remove_html: bool = True,
        normalize_whitespace: bool = True,
        mask_sensitive: bool = False,
        dedup_by_url: bool = True,
        min_content_length: int = 10,
        max_content_length: int = 10000,
    ) -> None:
        """Initialize DataCleaner.

        Args:
            remove_html: Whether to remove HTML tags
            normalize_whitespace: Whether to normalize whitespace
            mask_sensitive: Whether to mask sensitive data (emails, phones, ID cards)
            dedup_by_url: Whether to deduplicate by URL
            min_content_length: Minimum content length to keep
            max_content_length: Maximum content length (truncates if longer)
        """
        self.remove_html = remove_html
        self.normalize_whitespace = normalize_whitespace
        self.mask_sensitive = mask_sensitive
        self.dedup_by_url = dedup_by_url
        self.min_content_length = min_content_length
        self.max_content_length = max_content_length

        self._seen_urls: Set[str] = set()
        self._seen_hashes: Set[str] = set()

    def clean(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Clean a single result dict.

        Args:
            data: Raw result dict

        Returns:
            Cleaned result dict, or None if should be filtered out
        """
        if not data:
            return None

        # Make a copy to avoid modifying original
        cleaned = dict(data)

        # Deduplication check
        if self.dedup_by_url:
            url = cleaned.get("url", "")
            if url and url in self._seen_urls:
                logger.debug("Duplicate URL filtered: %s", url)
                return None
            if url:
                self._seen_urls.add(url)

        # Clean text fields
        for key, value in cleaned.items():
            if isinstance(value, str):
                cleaned[key] = self.clean_text(value)
            elif isinstance(value, list):
                cleaned[key] = self.clean_list(value)

        # Normalize specific fields
        cleaned = self._normalize_fields(cleaned)

        # Filter by content length
        content = (
            cleaned.get("content", "")
            or cleaned.get("content_preview", "")
            or cleaned.get("description", "")
        )
        if len(content) < self.min_content_length:
            logger.debug("Content too short, filtered: %s", cleaned.get("url", ""))
            return None

        # Truncate if too long
        if len(content) > self.max_content_length:
            for key in ["content", "content_preview", "description"]:
                if key in cleaned and isinstance(cleaned[key], str):
                    cleaned[key] = cleaned[key][: self.max_content_length] + "..."

        # Add hash for dedup
        cleaned["_hash"] = self._compute_hash(cleaned)

        return cleaned

    def clean_batch(self, data_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Clean a batch of results.

        Args:
            data_list: List of raw result dicts

        Returns:
            List of cleaned result dicts (filtered and deduplicated)
        """
        cleaned_list = []

        for data in data_list:
            cleaned = self.clean(data)
            if cleaned:
                # Check hash dedup
                content_hash = cleaned.get("_hash", "")
                if content_hash and content_hash in self._seen_hashes:
                    logger.debug("Duplicate content filtered by hash")
                    continue
                if content_hash:
                    self._seen_hashes.add(content_hash)

                cleaned_list.append(cleaned)

        logger.info("Cleaned %d/%d results", len(cleaned_list), len(data_list))
        return cleaned_list

    def clean_text(self, text: str) -> str:
        """Clean a text string.

        Args:
            text: Raw text

        Returns:
            Cleaned text
        """
        if not text:
            return ""

        # Remove HTML tags
        if self.remove_html:
            text = self._remove_html_tags(text)

        # Decode HTML entities
        text = self._decode_entities(text)

        # Normalize whitespace
        if self.normalize_whitespace:
            text = self._normalize_whitespace(text)

        # Mask sensitive data if enabled
        if self.mask_sensitive:
            text = self._mask_sensitive_data(text)

        return text.strip()

    def clean_list(self, items: List[Any]) -> List[Any]:
        """Clean a list of items.

        Args:
            items: Raw list

        Returns:
            Cleaned list with duplicates removed
        """
        if not items:
            return []

        cleaned = []
        seen = set()

        for item in items:
            if isinstance(item, str):
                cleaned_item = self.clean_text(item)
                if cleaned_item and cleaned_item not in seen:
                    cleaned.append(cleaned_item)
                    seen.add(cleaned_item)
            elif item not in seen:
                cleaned.append(item)
                try:
                    seen.add(item)
                except TypeError:
                    pass  # unhashable types (list/dict) can't go in set, skip dedup

        return cleaned

    def _normalize_fields(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize specific fields in the data."""
        # Normalize price fields
        for price_key in ["price", "original_price", "sale_price"]:
            if price_key in data and data[price_key]:
                data[price_key] = self.normalize_price(data[price_key])

        # Normalize count fields
        for count_key in [
            "like_count",
            "comment_count",
            "collect_count",
            "play_count",
            "view_count",
            "share_count",
            "reply_count",
            "repost_count",
            "sales_count",
            "upvotes",
        ]:
            if count_key in data and data[count_key]:
                data[count_key] = self.normalize_count(data[count_key])

        # Normalize date fields
        for date_key in ["publish_time", "publish_date", "crawled_at", "create_time"]:
            if date_key in data and data[date_key]:
                data[date_key] = self.normalize_date(data[date_key])

        # Normalize URL fields
        for url_key in ["url", "image_url", "video_url"]:
            if url_key in data and data[url_key]:
                data[url_key] = self.normalize_url(data[url_key])

        return data

    def _remove_html_tags(self, text: str) -> str:
        """Remove HTML tags from text."""
        return _HTML_TAG_PATTERN.sub("", text)

    def _decode_entities(self, text: str) -> str:
        """Decode HTML entities."""
        for entity, replacement in _HTML_ENTITIES.items():
            text = text.replace(entity, replacement)
        return text

    def _normalize_whitespace(self, text: str) -> str:
        """Normalize whitespace characters."""
        return _MULTI_SPACE_PATTERN.sub(" ", text)

    def _mask_sensitive_data(self, text: str) -> str:
        """Mask sensitive data like emails, phone numbers, ID cards."""
        # Mask emails
        text = _EMAIL_PATTERN.sub(
            lambda m: m.group(0)[:3] + "***@" + m.group(0).split("@")[1], text
        )

        # Mask phone numbers
        text = _PHONE_PATTERN.sub(
            lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:], text
        )

        # Mask ID cards
        text = _ID_CARD_PATTERN.sub(
            lambda m: m.group(0)[:6] + "********" + m.group(0)[-4:], text
        )

        return text

    def normalize_price(self, price: Union[str, int, float]) -> str:
        """Normalize price to standard format.

        Args:
            price: Raw price value

        Returns:
            Normalized price string (e.g., "123.45")
        """
        if isinstance(price, (int, float)):
            return f"{price:.2f}"

        price_str = str(price).strip()
        if not price_str:
            return ""

        # Try to extract number from price string
        for pattern in _PRICE_PATTERNS:
            match = pattern.search(price_str)
            if match:
                try:
                    value = float(match.group(1))
                    return f"{value:.2f}"
                except (ValueError, IndexError):
                    continue

        return price_str

    def normalize_count(self, count: Union[str, int, float]) -> str:
        """Normalize count values (handle Chinese units like 万, 亿).

        Args:
            count: Raw count value

        Returns:
            Normalized count string
        """
        if isinstance(count, (int, float)):
            return str(int(count))

        count_str = str(count).strip()
        if not count_str:
            return "0"

        # Handle Chinese units
        multiplier = 1
        number_part = count_str

        if "亿" in count_str:
            multiplier = 100000000
            number_part = count_str.replace("亿", "")
        elif "万" in count_str:
            multiplier = 10000
            number_part = count_str.replace("万", "")
        elif "w" in count_str.lower():
            multiplier = 10000
            number_part = count_str.lower().replace("w", "")

        # Extract number
        try:
            # Remove non-numeric characters except .
            number_part = re.sub(r"[^\d.]", "", number_part)
            if number_part:
                value = float(number_part) * multiplier
                return str(int(value))
        except ValueError:
            pass

        # Return as is if can't parse
        return count_str

    def normalize_date(self, date: Union[str, datetime]) -> str:
        """Normalize date to ISO format.

        Args:
            date: Raw date value

        Returns:
            Normalized date string in ISO format
        """
        if isinstance(date, datetime):
            return date.isoformat()

        date_str = str(date).strip()
        if not date_str:
            return ""

        # Try relative time patterns
        for pattern, get_seconds in _RELATIVE_TIME_PATTERNS:
            match = pattern.search(date_str)
            if match:
                seconds = get_seconds(match)
                dt = datetime.now(timezone.utc).timestamp() - seconds
                return datetime.fromtimestamp(dt, tz=timezone.utc).isoformat()

        # Try absolute date patterns
        for pattern, fmt in _DATE_PATTERNS:
            match = pattern.search(date_str)
            if match:
                try:
                    # Handle year-less dates
                    if "%Y" not in fmt:
                        year = datetime.now().year
                        date_str_with_year = f"{year}年{match.group(0)}"
                        fmt_with_year = f"%Y年{fmt}"
                        dt = datetime.strptime(date_str_with_year, fmt_with_year)
                    else:
                        dt = datetime.strptime(match.group(0), fmt)
                    return dt.isoformat()
                except ValueError:
                    continue

        # Return as is if can't parse
        return date_str

    def normalize_url(self, url: str) -> str:
        """Normalize URL.

        Args:
            url: Raw URL

        Returns:
            Normalized URL
        """
        if not url:
            return ""

        url = url.strip()

        # Add protocol if missing
        if url.startswith("//"):
            url = "https:" + url
        elif not url.startswith(("http://", "https://")):
            url = "https://" + url

        # Remove tracking parameters (common ones)
        tracking_params = [
            "utm_source",
            "utm_medium",
            "utm_campaign",
            "utm_content",
            "utm_term",
        ]
        parsed = urlparse(url)
        if parsed.query:
            params = parsed.query.split("&")
            filtered_params = [
                p for p in params if not any(tp in p for tp in tracking_params)
            ]
            if filtered_params:
                url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{'&'.join(filtered_params)}"
            else:
                url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"

        return url

    def _compute_hash(self, data: Dict[str, Any]) -> str:
        """Compute a hash for deduplication based on key fields."""
        # Use URL + title + content for hash
        hash_fields = [
            str(data.get("url", "")),
            str(data.get("title", "")),
            str(
                data.get("content", "")
                or data.get("content_preview", "")
                or data.get("description", "")
            )[:200],
        ]

        hash_str = "|".join(hash_fields)
        return hashlib.md5(hash_str.encode("utf-8")).hexdigest()

    def reset(self) -> None:
        """Reset deduplication state."""
        self._seen_urls.clear()
        self._seen_hashes.clear()


def clean_text(text: str, **kwargs) -> str:
    """Convenience function to clean a single text string."""
    cleaner = DataCleaner(**kwargs)
    return cleaner.clean_text(text)


def clean_batch(data_list: List[Dict[str, Any]], **kwargs) -> List[Dict[str, Any]]:
    """Convenience function to clean a batch of results."""
    cleaner = DataCleaner(**kwargs)
    return cleaner.clean_batch(data_list)
