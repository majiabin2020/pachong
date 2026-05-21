"""Utility functions: text extraction, URL resolution, fingerprint management."""

from __future__ import annotations

import asyncio
import logging
import random
import re
from typing import Any, List, Optional, Dict
from urllib.parse import urlparse, urljoin

from bs4 import BeautifulSoup

from pachong.config import (
    USER_AGENTS,
    PLATFORM_HEADERS,
    ACCEPT_LANGUAGE,
    SCREEN_RESOLUTIONS,
    TIMEZONES,
    LANGUAGES,
)

logger = logging.getLogger("pachong.utils")

# Regex for filtering repeated-digit IDs (e.g., 1111111111)
DUP_DIGIT_FILTER = re.compile(r"^(\d)\1{4,}")


def text(elem: Any) -> str:
    """Safely extract stripped text from a BeautifulSoup element."""
    return elem.get_text(strip=True) if elem else ""


def select_text(soup: BeautifulSoup, selectors: str) -> str:
    """Select first matching element and return its stripped text."""
    elem = soup.select_one(selectors)
    return text(elem)


def resolve_url(href: str, base_url: str = "") -> str:
    """Resolve a potentially relative URL to absolute.

    Args:
        href: URL or relative path
        base_url: Base URL for relative paths

    Returns:
        Resolved absolute URL
    """
    if not href:
        return ""
    # Skip non-HTTP schemes
    if any(
        href.startswith(s) for s in ("javascript:", "mailto:", "tel:", "data:", "#")
    ):
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("http"):
        return href
    if base_url:
        return urljoin(base_url, href)
    return href


def get_domain(url: str) -> str:
    """Extract domain from URL.

    Args:
        url: URL string

    Returns:
        Domain name (netloc)
    """
    try:
        parsed = urlparse(url)
        return parsed.netloc
    except Exception:
        return ""


# Backward compatibility alias
extract_domain = get_domain


def normalize_url(url: str) -> str:
    """Normalize URL by adding scheme if missing.

    Args:
        url: URL string

    Returns:
        Normalized URL with https:// scheme
    """
    if not url:
        return ""

    url = url.strip()

    if url.startswith("//"):
        return "https:" + url

    if not url.startswith(("http://", "https://")):
        return "https://" + url

    return url


def validate_url(url: str) -> bool:
    """Validate if a string is a valid URL.

    Args:
        url: String to validate

    Returns:
        True if valid URL, False otherwise
    """
    if not url:
        return False

    try:
        result = urlparse(url)
        return all([result.scheme, result.netloc])
    except Exception:
        return False


def is_valid_response(html: Optional[str], min_length: int = 100) -> bool:
    """Check if HTML response is valid and contains meaningful content.

    Args:
        html: HTML content
        min_length: Minimum length for valid content

    Returns:
        True if valid, False otherwise
    """
    if not html:
        return False

    if len(html) < min_length:
        return False

    # Check for common error indicators
    error_indicators = [
        "404 Not Found",
        "403 Forbidden",
        "500 Internal Server Error",
        "Access Denied",
        "请登录",
        "需要登录",
        "页面不存在",
    ]

    html_lower = html.lower()
    for indicator in error_indicators:
        if indicator.lower() in html_lower:
            return False

    return True


class FingerprintManager:
    """Manages browser fingerprint headers for anti-detection.

    Features:
    - 50+ User-Agent rotation
    - Realistic Sec-Ch-Ua headers
    - Random screen resolution
    - Timezone rotation
    - Language rotation
    - Platform-specific headers
    """

    # Sec-Ch-Ua templates for different Chrome versions
    _SEC_CH_UA_TEMPLATES = [
        '"Chromium";v="{v}", "Google Chrome";v="{v}", "Not-A.Brand";v="99"',
        '"Chromium";v="{v}", "Not:A-Brand";v="8", "Google Chrome";v="{v}"',
        '"Google Chrome";v="{v}", "Chromium";v="{v}", "Not-A.Brand";v="24"',
        '"Chromium";v="{v}", "Google Chrome";v="{v}", "Not=A?Brand";v="99"',
    ]

    _SEC_FETCH_SITE = ["same-origin", "same-site", "none", "cross-site"]
    _SEC_FETCH_MODE = ["navigate", "cors", "no-cors"]
    _SEC_FETCH_DEST = ["document", "empty", "script"]

    def __init__(self) -> None:
        self._ua_index = 0
        self._used_uas: set = set()

    def get_random_ua(self) -> str:
        """Return a random User-Agent string, avoiding recent repeats."""
        # Try to pick a UA that hasn't been used recently
        available = [ua for ua in USER_AGENTS if ua not in self._used_uas]
        if not available:
            self._used_uas.clear()
            available = USER_AGENTS

        ua = random.choice(available)
        self._used_uas.add(ua)

        # Keep only last 10 UAs in the used set
        if len(self._used_uas) > 10:
            self._used_uas.pop()

        return ua

    def get_next_ua(self) -> str:
        """Return next User-Agent in rotation."""
        ua = USER_AGENTS[self._ua_index % len(USER_AGENTS)]
        self._ua_index += 1
        return ua

    def get_mobile_ua(self) -> str:
        """Return a random mobile User-Agent."""
        from pachong.config import MOBILE_USER_AGENTS

        return random.choice(MOBILE_USER_AGENTS)

    @staticmethod
    def _detect_platform(ua: str) -> str:
        """Detect OS platform from User-Agent string."""
        if "Macintosh" in ua:
            return '"macOS"'
        if "Android" in ua:
            return '"Android"'
        if "iPhone" in ua or "iPad" in ua:
            return '"iOS"'
        if "Linux" in ua:
            return '"Linux"'
        return '"Windows"'

    @staticmethod
    def _extract_chrome_version(ua: str) -> str:
        """Extract Chrome version from UA, default to 125."""
        m = re.search(r"Chrome/(\d+)", ua)
        return m.group(1) if m else "125"

    def get_random_resolution(self) -> Dict[str, int]:
        """Return a random screen resolution."""
        return random.choice(SCREEN_RESOLUTIONS)

    def get_random_timezone(self) -> str:
        """Return a random timezone."""
        return random.choice(TIMEZONES)

    def get_random_language(self) -> str:
        """Return a random language."""
        return random.choice(LANGUAGES)

    def get_headers(
        self, platform: str = "", cookie: Optional[str] = None, mobile: bool = False
    ) -> Dict[str, str]:
        """Generate a complete set of browser-like headers.

        Args:
            platform: Platform name for platform-specific headers
            cookie: Optional cookie string to include
            mobile: Whether to use mobile User-Agent

        Returns:
            Dict of header name -> value
        """
        if mobile:
            ua = self.get_mobile_ua()
        else:
            ua = self.get_random_ua()

        chrome_version = self._extract_chrome_version(ua)

        headers: Dict[str, str] = {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": self.get_random_language(),
            "Accept-Encoding": "gzip, deflate, br",
            "Cache-Control": "no-cache",
            "Sec-Ch-Ua": random.choice(self._SEC_CH_UA_TEMPLATES).format(
                v=chrome_version
            ),
            "Sec-Ch-Ua-Mobile": "?1" if mobile or "Mobile" in ua else "?0",
            "Sec-Ch-Ua-Platform": self._detect_platform(ua),
            "Sec-Fetch-Site": random.choice(self._SEC_FETCH_SITE),
            "Sec-Fetch-Mode": random.choice(self._SEC_FETCH_MODE),
            "Sec-Fetch-Dest": random.choice(self._SEC_FETCH_DEST),
            "Upgrade-Insecure-Requests": "1",
        }

        # Merge platform-specific headers
        if platform and platform in PLATFORM_HEADERS:
            headers.update(PLATFORM_HEADERS[platform])

        if cookie:
            headers["Cookie"] = cookie

        return headers


def extract_image_urls(soup: BeautifulSoup, selectors: str) -> List[str]:
    """Extract unique image URLs from soup using CSS selectors.

    Handles protocol-relative URLs (//) and deduplicates.
    """
    urls: List[str] = []
    seen: set = set()
    for img in soup.select(selectors):
        src = img.get("src") or img.get("data-src") or ""
        if src:
            if src.startswith("//"):
                src = "https:" + src
            if src not in seen:
                urls.append(src)
                seen.add(src)
    return urls


def is_valid_numeric_id(item_id: str, min_len: int = 10, max_len: int = 15) -> bool:
    """Validate a numeric product ID, filtering out repeated-digit patterns."""
    if not item_id.isdigit() or not (min_len <= len(item_id) <= max_len):
        return False
    return not DUP_DIGIT_FILTER.match(item_id) and not item_id.startswith("000")


def extract_tags(soup: BeautifulSoup, selectors: str) -> List[str]:
    """Extract unique tag texts from soup using CSS selectors."""
    tags: List[str] = []
    seen: set = set()
    for elem in soup.select(selectors):
        t = elem.get_text(strip=True)
        if t and t not in seen:
            tags.append(t)
            seen.add(t)
    return tags


def truncate_text(text: str, max_len: int = 500) -> str:
    """Truncate text to max_len, appending '...' if truncated."""
    if len(text) > max_len:
        return text[:max_len] + "..."
    return text


async def extract_html_content(response: Any, min_length: int = 100) -> str:
    """Extract HTML content from a response object (StealthyFetcher or similar).

    Tries html_content, text, content attributes. Handles bytes and async callables.
    """
    for attr in ("html_content", "text", "content"):
        if hasattr(response, attr):
            val = getattr(response, attr)
            if val:
                if isinstance(val, bytes):
                    val = val.decode("utf-8", errors="ignore")
                if callable(val):
                    try:
                        val = await val()
                    except Exception as e:
                        logger.debug("Failed to extract content via %s: %s", attr, e)
                        continue
                if isinstance(val, str) and len(val) > min_length:
                    return val
    return ""


def safe_select(soup: Any, selector: str, default: str = "") -> str:
    """Safely select an element and get its text.

    Args:
        soup: BeautifulSoup object or element
        selector: CSS selector
        default: Default value if not found

    Returns:
        Text content of the element or default value
    """
    try:
        elem = soup.select_one(selector)
        if elem:
            return elem.get_text(strip=True)
    except Exception:
        pass
    return default


def safe_select_attr(soup: Any, selector: str, attr: str, default: str = "") -> str:
    """Safely select an element and get an attribute value.

    Args:
        soup: BeautifulSoup object or element
        selector: CSS selector
        attr: Attribute name
        default: Default value if not found

    Returns:
        Attribute value or default
    """
    try:
        elem = soup.select_one(selector)
        if elem:
            return elem.get(attr, default)
    except Exception:
        pass
    return default


def safe_select_all(soup: Any, selector: str) -> List[Any]:
    """Safely select all matching elements.

    Args:
        soup: BeautifulSoup object or element
        selector: CSS selector

    Returns:
        List of matching elements (empty list if none found)
    """
    try:
        return soup.select(selector)
    except Exception:
        return []


def extract_json_from_html(html: str, pattern: str) -> Optional[Any]:
    """Extract JSON data from HTML using regex pattern.

    Args:
        html: HTML content
        pattern: Regex pattern with one capture group for JSON

    Returns:
        Parsed JSON or None if not found
    """
    import json

    try:
        match = re.search(pattern, html, re.DOTALL)
        if match:
            json_str = match.group(1)
            return json.loads(json_str)
    except (json.JSONDecodeError, Exception):
        pass
    return None


def clean_html_text(text: str) -> str:
    """Clean HTML text by removing tags and normalizing whitespace.

    Note: For more comprehensive cleaning, use pachong.cleaner.DataCleaner.

    Args:
        text: Raw text potentially containing HTML

    Returns:
        Cleaned text
    """
    if not text:
        return ""

    # Remove HTML tags
    text = re.sub(r"<[^>]+>", "", text)

    # Decode common HTML entities
    entities = {
        "&amp;": "&",
        "&lt;": "<",
        "&gt;": ">",
        "&quot;": '"',
        "&#39;": "'",
        "&nbsp;": " ",
        "\xa0": " ",
    }
    for entity, replacement in entities.items():
        text = text.replace(entity, replacement)

    # Normalize whitespace
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def retry_on_failure(max_retries: int = 3, delay: float = 1.0, backoff: float = 2.0):
    """Decorator for retrying functions on failure.

    Args:
        max_retries: Maximum number of retry attempts
        delay: Initial delay between retries in seconds
        backoff: Multiplier for delay after each retry

    Usage:
        @retry_on_failure(max_retries=3)
        async def my_function():
            ...
    """

    def decorator(func):
        async def wrapper(*args, **kwargs):
            last_exception = None
            current_delay = delay

            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    last_exception = e
                    if attempt < max_retries:
                        logger.warning(
                            "Attempt %d/%d failed: %s. Retrying in %.1fs...",
                            attempt + 1,
                            max_retries,
                            e,
                            current_delay,
                        )
                        await asyncio.sleep(current_delay)
                        current_delay *= backoff
                    else:
                        logger.error("All %d attempts failed: %s", max_retries, e)

            raise last_exception

        return wrapper

    return decorator


# Singleton fingerprint manager
fingerprint_manager = FingerprintManager()
