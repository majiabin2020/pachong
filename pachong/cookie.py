"""Cookie pool management, guides, and validation."""

from __future__ import annotations

import logging
import time
from typing import Optional, List, Set, Dict

logger = logging.getLogger("pachong.cookie")

# Platform -> cookie guide info
COOKIE_GUIDES: Dict[str, Dict] = {
    "wechat": {
        "name": "微信公众号 (WeChat Public Account)",
        "login_url": "https://mp.weixin.qq.com/",
        "required_keys": ["wxtokenkey", "pass_ticket", "appmsg_token"],
        "extra_steps": [
            "1. 打开 https://mp.weixin.qq.com/ 并扫码登录",
            "2. 进入任意公众号文章页面（如 https://mp.weixin.qq.com/s/xxxxx）",
            "3. F12 -> Network -> 刷新页面",
            "4. 点击第一个请求，在 Request Headers 中找到 Cookie",
        ],
        "validity": "约 2~4 小时（建议每次使用前重新获取）",
        "tips": "如果抓取时返回登录页，说明 Cookie 已过期，需要重新获取",
    },
    "xiaohongshu": {
        "name": "小红书 (Xiaohongshu)",
        "login_url": "https://www.xiaohongshu.com/",
        "required_keys": ["web_session", "webId", "a1", "xsecappid"],
        "extra_steps": [
            "1. 打开 https://www.xiaohongshu.com/ 并登录（支持手机号/微信/微博）",
            "2. 在首页搜索框输入任意关键词并搜索",
            "3. F12 -> Network -> 刷新页面",
            '4. 找到类似 "notes?keyword=xxx" 的请求，复制其 Cookie',
        ],
        "validity": "约 1~3 天",
        "tips": "小红书 Cookie 过期很快，建议配合 cookie_pool 使用多个账号轮换",
    },
    "douyin": {
        "name": "抖音 (Douyin)",
        "login_url": "https://www.douyin.com/",
        "required_keys": ["sessionid", "msToken", "ttwid", "odin_tt"],
        "extra_steps": [
            "1. 打开 https://www.douyin.com/ 并登录（手机号验证码最稳定）",
            "2. 在搜索框输入关键词搜索",
            '3. F12 -> Network -> 找到类似 "search?keyword=xxx" 的请求',
            "4. 右键该请求 -> Copy -> Copy as cURL，从中提取 Cookie 字段",
        ],
        "validity": "约 1~7 天",
        "tips": "抖音反爬非常严格，建议使用 cookie_pool 配合代理使用",
    },
    "kuaishou": {
        "name": "快手 (Kuaishou)",
        "login_url": "https://www.kuaishou.com/",
        "required_keys": [
            "clientid",
            "did",
            "kuaishou.server.web_st",
            "kuaishou.server.web_ph",
        ],
        "extra_steps": [
            "1. 打开 https://www.kuaishou.com/ 并登录",
            "2. 搜索任意关键词",
            '3. F12 -> Network -> 找到类似 "search?searchKey=xxx" 的请求',
            "4. 复制该请求的 Cookie",
        ],
        "validity": "约 3~7 天",
        "tips": "快手 Cookie 相对耐用，但仍建议定期更新",
    },
    "taobao": {
        "name": "淘宝 (Taobao)",
        "login_url": "https://login.taobao.com/",
        "required_keys": ["_tb_token_", "cookie2", "sg", "cna", "tk"],
        "extra_steps": [
            "1. 打开 https://login.taobao.com/ 并登录（扫码登录最稳定）",
            "2. 搜索任意商品关键词",
            '3. F12 -> Network -> 找到类似 "search?q=xxx" 的请求',
            "4. 复制该请求的完整 Cookie（淘宝 Cookie 很长，务必复制完整）",
        ],
        "validity": "约 1~3 天",
        "tips": "淘宝 Cookie 极易过期，且反爬极严。强烈建议使用 cookie_pool + 代理",
    },
    "jd": {
        "name": "京东 (JD)",
        "login_url": "https://passport.jd.com/",
        "required_keys": ["thor", "pwdt_id", "shshshfp", "shshshfpa", "wlfstk_smdl"],
        "extra_steps": [
            "1. 打开 https://www.jd.com/ 并登录",
            "2. 搜索任意商品关键词",
            '3. F12 -> Network -> 找到类似 "s_new.php?keyword=xxx" 的请求',
            "4. 复制该请求的 Cookie",
        ],
        "validity": "约 3~7 天",
        "tips": "京东 Cookie 比淘宝耐用，但仍建议定期更新",
    },
    "zhihu": {
        "name": "知乎 (Zhihu)",
        "login_url": "https://www.zhihu.com/",
        "required_keys": ["z_c0", "d_c0", "KMSession"],
        "extra_steps": [
            "1. 打开 https://www.zhihu.com/ 并登录（手机号/微信均可）",
            "2. 在搜索框输入关键词并搜索",
            '3. F12 -> Network -> 找到类似 "search_v3?t=general&q=xxx" 的请求',
            "4. 复制该请求的 Cookie",
        ],
        "validity": "约 7~14 天",
        "tips": "知乎基础访问不需要 Cookie，但带 Cookie 可避免限速，建议定期更新",
    },
    "weibo": {
        "name": "微博 (Weibo)",
        "login_url": "https://weibo.com/",
        "required_keys": ["SUB", "SUBP", "ALF", "SSOLoginState"],
        "extra_steps": [
            "1. 打开 https://weibo.com/ 并登录（扫码登录最稳定）",
            "2. 在搜索框输入关键词并搜索",
            '3. F12 -> Network -> 找到类似 "api/container/getIndex?containerid=100103type=1&q=xxx" 的请求',
            "4. 复制该请求的 Cookie（务必复制完整，字段较多）",
        ],
        "validity": "约 1~7 天",
        "tips": "微博搜索必须带 Cookie，反爬较严，建议配合 cookie_pool + 代理",
    },
    "bilibili": {
        "name": "B站 (Bilibili)",
        "login_url": "https://passport.bilibili.com/login",
        "required_keys": [],  # No cookie required
        "extra_steps": [
            "1. B站搜索不需要 Cookie",
            "2. 如需抓取个人收藏等，请登录后获取 Cookie",
        ],
        "validity": "不需要 Cookie 即可搜索",
        "tips": "B站搜索API公开可用，不需要Cookie",
    },
    "tieba": {
        "name": "百度贴吧 (Tieba)",
        "login_url": "https://tieba.baidu.com/",
        "required_keys": [],  # No cookie required
        "extra_steps": [
            "1. 贴吧搜索不需要 Cookie",
            "2. 使用静态 HTML 抓取即可",
        ],
        "validity": "不需要 Cookie",
        "tips": "贴吧搜索是静态页面，不需要Cookie",
    },
}

# Default cooldown time for invalid cookies (seconds)
DEFAULT_COOKIE_COOLDOWN = 300  # 5 minutes


class CookiePoolExhausted(Exception):
    """Raised when all cookies in the pool are invalid/exhausted."""

    pass


class CookiePool:
    """Manages cookie rotation with automatic invalidation and cooldown.

    Features:
    - Round-robin cookie rotation
    - Automatic invalidation marking
    - Cooldown mechanism: invalid cookies become available again after cooldown
    - Clear exhaustion detection
    """

    def __init__(
        self,
        cookies: Optional[List[str]] = None,
        cooldown_seconds: int = DEFAULT_COOKIE_COOLDOWN,
    ) -> None:
        self._cookies = cookies or []
        self._index = 0
        self._invalid: Set[str] = set()
        self._invalid_timestamps: Dict[str, float] = {}
        self._cooldown_seconds = cooldown_seconds

    def get_next(self, raise_on_exhausted: bool = False) -> Optional[str]:
        """Get next valid cookie from the pool.

        Args:
            raise_on_exhausted: If True, raise CookiePoolExhausted when no valid cookies

        Returns:
            Cookie string or None if no valid cookies available

        Raises:
            CookiePoolExhausted: If raise_on_exhausted=True and no valid cookies
        """
        if not self._cookies:
            if raise_on_exhausted:
                raise CookiePoolExhausted("No cookies configured in the pool")
            return None

        # Check for cookies that have completed cooldown
        self._reset_cooled_down_cookies()

        attempts = 0
        while attempts < len(self._cookies):
            self._index = (self._index + 1) % len(self._cookies)
            cookie = self._cookies[self._index]
            if cookie not in self._invalid:
                return cookie
            attempts += 1

        # All cookies are invalid
        if raise_on_exhausted:
            raise CookiePoolExhausted(
                f"All {len(self._cookies)} cookies are invalid. "
                f"Cooldown: {self._cooldown_seconds}s"
            )

        logger.warning(
            "[CookiePool] All %d cookies exhausted. "
            "Invalid cookies will be available again after %ds cooldown.",
            len(self._cookies),
            self._cooldown_seconds,
        )
        return None

    def mark_invalid(self, cookie: str) -> None:
        """Mark a cookie as invalid with cooldown.

        The cookie will become available again after cooldown_seconds.

        Args:
            cookie: Cookie string to mark as invalid
        """
        self._invalid.add(cookie)
        self._invalid_timestamps[cookie] = time.time()
        logger.info(
            "[CookiePool] Cookie marked invalid (cooldown %ds). Remaining valid: %d",
            self._cooldown_seconds,
            self.valid_count,
        )

    def _reset_cooled_down_cookies(self) -> None:
        """Reset cookies that have completed their cooldown period."""
        current_time = time.time()
        cooled_down = []

        for cookie in self._invalid:
            if cookie in self._invalid_timestamps:
                elapsed = current_time - self._invalid_timestamps[cookie]
                if elapsed >= self._cooldown_seconds:
                    cooled_down.append(cookie)

        for cookie in cooled_down:
            self._invalid.discard(cookie)
            del self._invalid_timestamps[cookie]
            logger.info("[CookiePool] Cookie cooldown completed, restored to pool")

    def reset_all(self) -> None:
        """Reset all invalid cookies (clear invalidation state)."""
        self._invalid.clear()
        self._invalid_timestamps.clear()
        logger.info("[CookiePool] All cookies reset to valid state")

    @property
    def has_cookies(self) -> bool:
        """Whether any cookies are configured."""
        return bool(self._cookies)

    @property
    def valid_count(self) -> int:
        """Number of cookies not currently marked invalid."""
        self._reset_cooled_down_cookies()
        return len(self._cookies) - len(self._invalid)

    @property
    def is_exhausted(self) -> bool:
        """Whether all cookies are currently invalid."""
        if not self._cookies:
            return True
        self._reset_cooled_down_cookies()
        return len(self._invalid) >= len(self._cookies)

    def __repr__(self) -> str:
        return "CookiePool(total=%d, valid=%d)" % (len(self._cookies), self.valid_count)


def get_cookie_guide(platform: str) -> None:
    """Print detailed cookie acquisition steps for the given platform.

    Args:
        platform: Platform name or 'all' for all platforms.
    """
    if platform == "all":
        for p in COOKIE_GUIDES:
            get_cookie_guide(p)
            logger.info("")
        return

    if platform not in COOKIE_GUIDES:
        valid = ", ".join(COOKIE_GUIDES.keys()) + ", all"
        logger.info("[CookieGuide] Unknown platform: '%s'", platform)
        logger.info("[CookieGuide] Valid platforms: %s", valid)
        return

    info = COOKIE_GUIDES[platform]
    logger.info("%s", "=" * 60)
    logger.info("  %s - Cookie 获取指南", info["name"])
    logger.info("%s", "=" * 60)
    logger.info("")
    logger.info("登录地址: %s", info["login_url"])
    logger.info("")
    logger.info("操作步骤:")
    for step in info["extra_steps"]:
        logger.info("  %s", step)
    logger.info("")
    logger.info("关键 Cookie 字段（至少包含一项即可）:")
    if info["required_keys"]:
        for key in info["required_keys"]:
            logger.info("  - %s", key)
    else:
        logger.info("  - 不需要 Cookie")
    logger.info("")
    logger.info("有效期: %s", info["validity"])
    logger.info("")
    logger.info("提示: %s", info["tips"])
    logger.info("%s", "=" * 60)


def validate_cookie(platform: str, cookie: str) -> Dict:
    """Validate that a cookie string contains required fields for a platform.

    Args:
        platform: Platform name
        cookie: Raw cookie string from browser

    Returns:
        Dict with keys: valid (bool), found (list), missing (list), tips (str)
    """
    if platform not in COOKIE_GUIDES:
        valid = ", ".join(COOKIE_GUIDES.keys())
        return {
            "valid": False,
            "found": [],
            "missing": [],
            "tips": "Unknown platform '%s'. Valid: %s" % (platform, valid),
        }

    required = COOKIE_GUIDES[platform]["required_keys"]

    # If no keys required, cookie is always valid
    if not required:
        return {
            "valid": True,
            "found": [],
            "missing": [],
            "tips": "此平台不需要 Cookie 即可使用",
        }

    cookie_lower = cookie.lower()
    found = [k for k in required if k.lower() in cookie_lower]
    missing = [k for k in required if k.lower() not in cookie_lower]

    if found:
        valid = True
        tips = ("已检测到 %d/%d 个关键字段。Cookie 看起来有效，可以尝试运行爬虫。") % (
            len(found),
            len(required),
        )
    else:
        valid = False
        tips = (
            "未检测到任何关键字段 (%s)。请确保复制了完整的 Cookie 字符串。"
        ) % ", ".join(required)

    if len(cookie) < 50 and not found:
        valid = False
        tips += " Cookie 长度过短，可能复制不完整。"

    return {
        "valid": valid,
        "found": found,
        "missing": missing,
        "tips": tips,
    }
