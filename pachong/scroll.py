"""Unified scroll-and-extract logic for infinite-scroll platforms.

Optimized with incremental ID extraction to avoid re-scanning processed content.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, List, Optional, Callable, Set

from pachong.utils import extract_html_content

logger = logging.getLogger("pachong.scroll")


def _extract_ids_from_html(
    html: str,
    patterns: List[re.Pattern],
    id_filter: Optional[Callable[[str], bool]] = None,
) -> Set[str]:
    """Extract unique IDs from HTML using regex patterns.

    Args:
        html: HTML content to scan
        patterns: List of compiled regex patterns
        id_filter: Optional callable to validate extracted IDs

    Returns:
        Set of unique extracted IDs
    """
    found: set = set()

    for pattern in patterns:
        for match in pattern.findall(html):
            if id_filter and not id_filter(match):
                continue
            found.add(match)
    return found


def _find_common_suffix_length(current: str, previous: str) -> int:
    """Find the length of the common suffix between two strings.

    This is used to find where new content starts in the HTML.

    Args:
        current: Current HTML string
        previous: Previous HTML string

    Returns:
        Index where the common suffix starts in current
    """
    # Find the minimum length
    min_len = min(len(current), len(previous))

    # Start from the end and find where they diverge
    for i in range(min_len):
        if current[len(current) - 1 - i] != previous[len(previous) - 1 - i]:
            return len(current) - i

    # If all compared characters match, the new content starts at min_len
    return min_len


def _extract_ids_incremental(
    current_html: str,
    previous_html: str,
    patterns: List[re.Pattern],
    id_filter: Optional[Callable[[str], bool]] = None,
) -> Set[str]:
    """Extract only new IDs by comparing with previous HTML.

    Optimized to only scan the newly added content portion.

    Args:
        current_html: Current full HTML content
        previous_html: Previous HTML content (to find new content)
        patterns: List of compiled regex patterns
        id_filter: Optional callable to validate extracted IDs

    Returns:
        Set of newly found IDs (not in previous_html)
    """
    if not previous_html:
        return _extract_ids_from_html(current_html, patterns, id_filter)

    # If current is shorter than or equal to previous, something changed completely
    if len(current_html) <= len(previous_html):
        # Fall back to full scan with set difference
        current_ids = _extract_ids_from_html(current_html, patterns, id_filter)
        prev_ids = _extract_ids_from_html(previous_html, patterns, id_filter)
        return current_ids - prev_ids

    # Find where new content starts by checking common suffix
    # This assumes new content is appended at the end (common for infinite scroll)
    new_content_start = _find_common_suffix_length(current_html, previous_html)

    # If we found a reasonable split point, only scan the new portion
    if (
        new_content_start < len(current_html)
        and new_content_start > len(current_html) // 2
    ):
        new_content = current_html[new_content_start:]
        return _extract_ids_from_html(new_content, patterns, id_filter)

    # Fallback: scan full current HTML and subtract previous IDs
    # This is O(n) but only happens when content structure changes significantly
    current_ids = _extract_ids_from_html(current_html, patterns, id_filter)
    prev_ids = _extract_ids_from_html(previous_html, patterns, id_filter)
    return current_ids - prev_ids


def _save_debug_html(html: str, path: str, prefix: str) -> None:
    """Save HTML to disk for debugging."""
    dirname = os.path.dirname(path)
    if dirname:
        os.makedirs(dirname, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    logger.debug("%sDebug HTML saved: %s (%d chars)", prefix, path, len(html))


async def _get_html_from_page(page: Any, full_response: Any, prefix: str) -> str:
    """Get HTML content from page object, with fallback to response attributes."""
    if page:
        try:
            html = await page.content()
            if html:
                return html
        except Exception as e:
            logger.warning("%sPage content error: %s", prefix, e)
    return await extract_html_content(full_response)


def _should_stop_scroll(
    current_len: int,
    prev_count: int,
    target_count: Optional[int],
    stale_passes: int,
    prefix: str,
) -> tuple:
    """Check if scrolling should stop. Returns (should_stop, new_stale_passes)."""
    if target_count and current_len >= target_count:
        logger.info(
            "%sReached target of %d unique IDs, stopping early", prefix, target_count
        )
        return True, stale_passes

    if current_len == prev_count:
        new_stale = stale_passes + 1
        if new_stale >= 3:
            logger.info("%sNo new IDs for %d passes, stopping early", prefix, new_stale)
            return True, new_stale
        return False, new_stale

    return False, 0


async def scroll_and_extract_ids(
    full_response: Any,
    patterns: List[re.Pattern],
    *,
    platform_label: str = "",
    max_scroll_passes: int = 30,
    scroll_delay: float = 3.0,
    target_count: Optional[int] = None,
    id_filter: Optional[Callable[[str], bool]] = None,
    debug_html_path: Optional[str] = None,
    debug: bool = False,
    use_incremental: bool = True,
    **kwargs: Any,
) -> List[str]:
    """Scroll a rendered page and extract IDs using regex patterns.

    Optimized with incremental extraction to avoid re-scanning processed content.

    Args:
        full_response: Response object from StealthyFetcher with .page attribute
        patterns: List of compiled regex patterns to extract IDs
        platform_label: Label for log messages
        max_scroll_passes: Number of scroll passes
        scroll_delay: Seconds to wait after each scroll
        target_count: Stop early when reaching this count
        id_filter: Optional callable to validate extracted IDs
        debug_html_path: If debug=True, save final HTML to this path
        debug: Whether to save debug HTML
        use_incremental: Whether to use incremental extraction (default: True)

    Returns:
        List of unique extracted ID strings
    """
    unique_ids: set = set()
    page = getattr(full_response, "page", None)
    html = ""
    previous_html = ""
    prefix = "[%s] " % platform_label if platform_label else ""
    stale_passes = 0
    scroll_error_count = 0

    for scroll_pass in range(max_scroll_passes):
        if page:
            try:
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
            except Exception as e:
                scroll_error_count += 1
                logger.warning("%sScroll error (%d/3): %s", prefix, scroll_error_count, e)
                # If multiple scroll errors occur, stop scrolling
                if scroll_error_count >= 3:
                    logger.error("%sToo many scroll errors (%d), stopping", prefix, scroll_error_count)
                    break

        await asyncio.sleep(scroll_delay)

        html = await _get_html_from_page(page, full_response, prefix)

        prev_count = len(unique_ids)

        # Use incremental extraction for better performance
        if use_incremental and previous_html:
            new_ids = _extract_ids_incremental(html, previous_html, patterns, id_filter)
            unique_ids.update(new_ids)
        else:
            unique_ids |= _extract_ids_from_html(html, patterns, id_filter)

        current_len = len(unique_ids)
        logger.info(
            "%sScroll pass %d/%d: found %d unique IDs (+%d new)",
            prefix,
            scroll_pass + 1,
            max_scroll_passes,
            current_len,
            current_len - prev_count,
        )

        stop, stale_passes = _should_stop_scroll(
            current_len,
            prev_count,
            target_count,
            stale_passes,
            prefix,
        )
        if stop:
            break

        # Store current HTML for next incremental comparison
        previous_html = html

    if debug and debug_html_path and html:
        _save_debug_html(html, debug_html_path, prefix)

    return list(unique_ids)
