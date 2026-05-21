"""Automated Cookie acquisition with browser automation.

This module provides automated login and cookie capture for supported platforms.
It uses patchright to launch a browser, waits for user to login manually,
then captures the cookies automatically.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Dict, List, Optional, Callable, Any
from pathlib import Path

try:
    from patchright.async_api import async_playwright, Browser, BrowserContext, Page

    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

from pachong.cookie import COOKIE_GUIDES, validate_cookie

logger = logging.getLogger("pachong.auto_cookie")


def _mask_cookie(cookie: str, show_chars: int = 8) -> str:
    """Mask cookie string for safe logging.

    Shows only the first and last few characters.

    Args:
        cookie: Cookie string to mask
        show_chars: Number of characters to show at start and end

    Returns:
        Masked cookie string
    """
    if not cookie:
        return ""
    if len(cookie) <= show_chars * 2:
        return "***"
    return f"{cookie[:show_chars]}...{cookie[-show_chars:]}"


# Platform login URLs and cookie detection patterns
PLATFORM_LOGIN_CONFIG: Dict[str, Dict[str, Any]] = {
    "xiaohongshu": {
        "login_url": "https://www.xiaohongshu.com/",
        "detection_url": "https://www.xiaohongshu.com/search_result?keyword=test&type=51",
        "cookie_keys": ["web_session", "a1", "webId"],
        "wait_for_login": True,
        "login_indicators": [".user-info", ".sidebar-user", ".user-name"],
        "timeout": 300,
    },
    "douyin": {
        "login_url": "https://www.douyin.com/",
        "detection_url": "https://www.douyin.com/search/test",
        "cookie_keys": ["sessionid", "msToken", "ttwid"],
        "wait_for_login": True,
        "login_indicators": [".user-info", ".avatar", ".login-success"],
        "timeout": 300,
    },
    "kuaishou": {
        "login_url": "https://www.kuaishou.com/",
        "detection_url": "https://www.kuaishou.com/search/video?searchKey=test",
        "cookie_keys": ["kuaishou.server.web_st", "clientid"],
        "wait_for_login": True,
        "login_indicators": [".user-info", ".avatar"],
        "timeout": 300,
    },
    "taobao": {
        "login_url": "https://login.taobao.com/",
        "detection_url": "https://s.taobao.com/search?q=test",
        "cookie_keys": ["_tb_token_", "cookie2", "sg"],
        "wait_for_login": True,
        "login_indicators": [".user-info", ".avatar", ".login-status"],
        "timeout": 300,
    },
    "jd": {
        "login_url": "https://passport.jd.com/new/login.aspx",
        "detection_url": "https://search.jd.com/Search?keyword=test",
        "cookie_keys": ["thor", "pwdt_id", "shshshfp"],
        "wait_for_login": True,
        "login_indicators": [".user-info", ".avatar", ".login-status"],
        "timeout": 300,
    },
    "zhihu": {
        "login_url": "https://www.zhihu.com/signin",
        "detection_url": "https://www.zhihu.com/search?type=content&q=test",
        "cookie_keys": ["z_c0", "d_c0"],
        "wait_for_login": True,
        "login_indicators": [".Avatar", ".user-info", ".AppHeader-userInfo"],
        "timeout": 300,
    },
    "weibo": {
        "login_url": "https://weibo.com/login.php",
        "detection_url": "https://s.weibo.com/weibo?q=test",
        "cookie_keys": ["SUB", "SUBP", "ALF"],
        "wait_for_login": True,
        "login_indicators": [".gn_name", ".user-info", ".avatar"],
        "timeout": 300,
    },
    "bilibili": {
        "login_url": "https://passport.bilibili.com/login",
        "detection_url": "https://search.bilibili.com/all?keyword=test",
        "cookie_keys": ["SESSDATA", "bili_jct", "DedeUserID"],
        "wait_for_login": True,
        "login_indicators": [".header-login-entry", ".avatar", ".user-info"],
        "timeout": 300,
    },
    "wechat": {
        "login_url": "https://mp.weixin.qq.com/",
        "detection_url": None,
        "cookie_keys": ["wxtokenkey", "pass_ticket", "appmsg_token"],
        "wait_for_login": True,
        "login_indicators": [".weui-desktop-account__nickname", ".user-info"],
        "timeout": 300,
    },
}


class AutoCookie:
    """Automated cookie acquisition with browser automation.

    Features:
    - Launch browser with visual feedback
    - Wait for user to complete login
    - Automatically capture and validate cookies
    - Save cookies to file for reuse
    - Support cookie pool management

    Usage:
        auto = AutoCookie()
        cookies = await auto.get_cookie('xiaohongshu')
        # or
        cookies = await auto.get_cookies_interactive()
    """

    def __init__(
        self,
        *,
        headless: bool = False,
        timeout: int = 300,
        save_path: str = "./cookies.json",
        chrome_path: Optional[str] = None,
    ) -> None:
        """Initialize AutoCookie.

        Args:
            headless: Whether to run browser in headless mode (default False for user interaction)
            timeout: Maximum time to wait for login in seconds
            save_path: Path to save cookies JSON file
            chrome_path: Optional path to Chrome executable
        """
        if not HAS_PLAYWRIGHT:
            raise ImportError(
                "patchright is required for auto cookie. "
                "Install with: pip install patchright && patchright install chromium"
            )

        self.headless = headless
        self.timeout = timeout
        self.save_path = save_path
        self.chrome_path = chrome_path
        self._cookies_cache: Dict[str, str] = {}

    async def get_cookie(
        self,
        platform: str,
        *,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> Optional[str]:
        """Get cookie for a single platform with browser automation.

        Args:
            platform: Platform name (e.g., 'xiaohongshu', 'douyin')
            on_status: Optional callback for status updates

        Returns:
            Cookie string or None if failed
        """
        if platform not in PLATFORM_LOGIN_CONFIG:
            self._log(on_status, f"Unknown platform: {platform}")
            self._log(
                on_status,
                f"Supported platforms: {', '.join(PLATFORM_LOGIN_CONFIG.keys())}",
            )
            return None

        config = PLATFORM_LOGIN_CONFIG[platform]
        self._log(on_status, f"\n{'=' * 60}")
        self._log(on_status, f"Starting automated cookie acquisition for: {platform}")
        self._log(on_status, f"{'=' * 60}")
        self._log(on_status, f"\nBrowser will open: {config['login_url']}")
        self._log(on_status, "Please login manually in the browser window.")
        self._log(
            on_status, f"You have {config['timeout']} seconds to complete login.\n"
        )

        try:
            cookie = await self._capture_cookie_with_browser(
                platform,
                config,
                on_status=on_status,
            )

            if cookie:
                self._log(on_status, "\nCookie captured successfully!")
                self._log(on_status, f"Cookie length: {len(cookie)} characters")
                self._log(on_status, f"Cookie preview: {_mask_cookie(cookie)}")

                # Validate the cookie
                validation = validate_cookie(platform, cookie)
                if validation["valid"]:
                    self._log(
                        on_status,
                        f"Cookie validation: PASSED ({len(validation['found'])}/{len(validation['missing']) + len(validation['found'])} keys found)",
                    )
                else:
                    self._log(
                        on_status, f"Cookie validation: WARNING - {validation['tips']}"
                    )

                # Save to cache
                self._cookies_cache[platform] = cookie

                # Save to file
                self._save_cookies()

                return cookie
            else:
                self._log(on_status, "\nFailed to capture cookie. Please try again.")
                return None

        except Exception as e:
            self._log(on_status, f"\nError during cookie acquisition: {e}")
            logger.error("Cookie acquisition failed: %s", e, exc_info=True)
            return None

    async def get_cookies_interactive(
        self,
        platforms: Optional[List[str]] = None,
    ) -> Dict[str, str]:
        """Interactive mode to get cookies for multiple platforms.

        Args:
            platforms: List of platform names. If None, will prompt user to select.

        Returns:
            Dict mapping platform name to cookie string
        """
        if platforms is None:
            platforms = self._select_platforms_interactive()

        cookies: Dict[str, str] = {}

        for platform in platforms:
            print(f"\n{'=' * 60}")
            print(f"Platform: {platform}")
            print(f"{'=' * 60}")

            cookie = await self.get_cookie(platform)
            if cookie:
                cookies[platform] = cookie
                print(f"[OK] Cookie captured for {platform}")
            else:
                print(f"[SKIP] Failed to capture cookie for {platform}")

            if platform != platforms[-1]:
                response = input("\nContinue to next platform? (y/n): ").strip().lower()
                if response != "y":
                    break

        print(f"\n{'=' * 60}")
        print(f"Summary: Captured {len(cookies)}/{len(platforms)} cookies")
        print(f"{'=' * 60}")

        return cookies

    async def _capture_cookie_with_browser(
        self,
        platform: str,
        config: Dict[str, Any],
        *,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> Optional[str]:
        """Launch browser and capture cookie after login."""
        async with async_playwright() as p:
            # Launch browser
            browser_args = {
                "headless": self.headless,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--disable-infobars",
                    "--start-maximized",
                ],
            }

            if self.chrome_path:
                browser_args["executable_path"] = self.chrome_path

            browser = await p.chromium.launch(**browser_args)

            try:
                # Create context with realistic viewport
                context = await browser.new_context(
                    viewport={"width": 1920, "height": 1080},
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                )

                # Add stealth scripts
                await context.add_init_script("""
                    // Overwrite navigator.webdriver
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => false,
                    });

                    // Overwrite chrome.runtime
                    window.chrome = {
                        runtime: {},
                    };

                    // Overwrite permissions
                    const originalQuery = window.navigator.permissions.query;
                    window.navigator.permissions.query = (parameters) => (
                        parameters.name === 'notifications' ?
                        Promise.resolve({ state: Notification.permission }) :
                        originalQuery(parameters)
                    );
                """)

                page = await context.new_page()

                # Navigate to login page
                self._log(on_status, f"Navigating to: {config['login_url']}")
                await page.goto(config["login_url"], wait_until="domcontentloaded")

                # Wait for login
                self._log(on_status, "Waiting for login...")
                cookie = await self._wait_for_login(
                    page, platform, config, on_status=on_status
                )

                return cookie

            finally:
                await browser.close()

    async def _wait_for_login(
        self,
        page: "Page",
        platform: str,
        config: Dict[str, Any],
        *,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> Optional[str]:
        """Wait for user to complete login and capture cookies."""
        start_time = time.time()
        timeout = config.get("timeout", self.timeout)

        while time.time() - start_time < timeout:
            # Check if login is detected
            if await self._check_login_detected(page, config):
                self._log(on_status, "Login detected! Capturing cookies...")

                # Wait a bit for cookies to be fully set
                await asyncio.sleep(2)

                # Get cookies
                cookies = await page.context.cookies()

                # Format as cookie string
                cookie_str = self._format_cookies(cookies)

                if cookie_str:
                    return cookie_str

            # Check for manual cookie capture button (user can press a key)
            try:
                # Try to get cookies and check if they contain required keys
                cookies = await page.context.cookies()
                cookie_str = self._format_cookies(cookies)

                if cookie_str and self._has_required_keys(
                    cookie_str, config.get("cookie_keys", [])
                ):
                    self._log(on_status, "Required cookie keys detected!")
                    return cookie_str
            except Exception:
                pass

            # Small delay before checking again
            await asyncio.sleep(1)

        self._log(on_status, f"Timeout ({timeout}s) reached. Login not completed.")
        return None

    async def _check_login_detected(
        self,
        page: "Page",
        config: Dict[str, Any],
    ) -> bool:
        """Check if login has been detected on the page."""
        # Check for login indicators (UI elements that appear after login)
        for selector in config.get("login_indicators", []):
            try:
                element = await page.query_selector(selector)
                if element:
                    return True
            except Exception:
                continue

        # Check URL change (some platforms redirect after login)
        current_url = page.url
        login_url = config["login_url"]
        if current_url != login_url and "login" not in current_url.lower():
            return True

        return False

    def _format_cookies(self, cookies: List[Dict]) -> str:
        """Format cookies list to cookie string."""
        if not cookies:
            return ""

        # Filter out unnecessary cookies and format
        cookie_parts = []
        for cookie in cookies:
            name = cookie.get("name", "")
            value = cookie.get("value", "")
            if name and value:
                cookie_parts.append(f"{name}={value}")

        return "; ".join(cookie_parts)

    def _has_required_keys(self, cookie_str: str, required_keys: List[str]) -> bool:
        """Check if cookie string contains at least one required key."""
        if not required_keys:
            return True

        cookie_lower = cookie_str.lower()
        return any(key.lower() in cookie_lower for key in required_keys)

    def _select_platforms_interactive(self) -> List[str]:
        """Interactive platform selection."""
        platforms = list(PLATFORM_LOGIN_CONFIG.keys())

        print("\nAvailable platforms:")
        for i, platform in enumerate(platforms, 1):
            config = PLATFORM_LOGIN_CONFIG[platform]
            print(f"  {i}. {platform} - {config.get('login_url', '')}")

        print("\nEnter platform numbers (comma-separated) or 'all' for all platforms:")
        response = input("> ").strip()

        if response.lower() == "all":
            return platforms

        selected = []
        for num in response.split(","):
            try:
                idx = int(num.strip()) - 1
                if 0 <= idx < len(platforms):
                    selected.append(platforms[idx])
            except ValueError:
                continue

        return selected if selected else platforms[:1]

    def _save_cookies(self) -> None:
        """Save cookies to file."""
        if not self._cookies_cache:
            return

        try:
            # Load existing cookies
            existing = {}
            if os.path.exists(self.save_path):
                with open(self.save_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)

            # Update with new cookies
            existing.update(self._cookies_cache)

            # Save
            with open(self.save_path, "w", encoding="utf-8") as f:
                json.dump(existing, f, indent=2, ensure_ascii=False)

            logger.info("Cookies saved to: %s", self.save_path)

        except Exception as e:
            logger.error("Failed to save cookies: %s", e)

    def load_cookies(self) -> Dict[str, str]:
        """Load cookies from file."""
        if not os.path.exists(self.save_path):
            return {}

        try:
            with open(self.save_path, "r", encoding="utf-8") as f:
                cookies = json.load(f)

            self._cookies_cache = cookies
            logger.info("Loaded %d cookies from: %s", len(cookies), self.save_path)
            return cookies

        except Exception as e:
            logger.error("Failed to load cookies: %s", e)
            return {}

    def get_cached_cookie(self, platform: str) -> Optional[str]:
        """Get cached cookie for a platform."""
        return self._cookies_cache.get(platform)

    def _log(self, callback: Optional[Callable[[str], None]], message: str) -> None:
        """Log message using callback or print."""
        if callback:
            callback(message)
        else:
            print(message)


async def get_cookie_interactive(
    platform: str,
    *,
    chrome_path: Optional[str] = None,
    timeout: int = 300,
) -> Optional[str]:
    """Convenience function to get cookie for a single platform.

    Args:
        platform: Platform name
        chrome_path: Optional path to Chrome executable
        timeout: Maximum time to wait for login in seconds

    Returns:
        Cookie string or None if failed
    """
    auto = AutoCookie(
        chrome_path=chrome_path,
        timeout=timeout,
    )
    return await auto.get_cookie(platform)


async def get_all_cookies_interactive(
    *,
    chrome_path: Optional[str] = None,
    timeout: int = 300,
) -> Dict[str, str]:
    """Convenience function to get cookies for all platforms interactively.

    Args:
        chrome_path: Optional path to Chrome executable
        timeout: Maximum time to wait for login in seconds

    Returns:
        Dict mapping platform name to cookie string
    """
    auto = AutoCookie(
        chrome_path=chrome_path,
        timeout=timeout,
    )
    return await auto.get_cookies_interactive()
