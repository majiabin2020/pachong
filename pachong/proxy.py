"""Proxy pool with domain-level cooldown."""

from __future__ import annotations

import time
import logging
from typing import Optional, List, Dict, Callable

logger = logging.getLogger('pachong.proxy')


class ProxyPool:
    """Manages proxy rotation with per-domain cooldown.

    Supports:
    - Static proxy list (round-robin)
    - Custom proxy getter function
    - Per-domain cooldown (proxy fails on taobao.com, still usable for bilibili.com)
    """

    def __init__(
        self,
        proxies: Optional[List[str]] = None,
        custom_getter: Optional[Callable[[], str]] = None,
        cooldown_seconds: float = 600.0,
        raise_on_exhausted: bool = False,
    ) -> None:
        self._proxies = proxies or []
        self._custom_getter = custom_getter
        self._cooldown = cooldown_seconds
        self._raise_on_exhausted = raise_on_exhausted
        self._index = 0
        # proxy -> domain -> fail_time
        self._failed: Dict[str, Dict[str, float]] = {}

    def _is_on_cooldown(self, proxy: str, domain: str) -> bool:
        """Check if proxy is on cooldown for a domain. Cleans up expired entries."""
        domain_fails = self._failed.get(proxy)
        if not domain_fails or domain not in domain_fails:
            return False
        elapsed = time.time() - domain_fails[domain]
        if elapsed < self._cooldown:
            return True
        del domain_fails[domain]
        return False

    def get_proxy(self, domain: str = '') -> Optional[str]:
        """Get next available proxy.

        Priority: custom_getter -> static list (round-robin).

        Args:
            domain: Target domain for cooldown check. Empty = skip check.

        Returns:
            Proxy URL string or None if no proxies configured.
        """
        if self._custom_getter:
            try:
                return self._custom_getter()
            except Exception as e:
                logger.warning("Custom proxy getter failed: %s", e)

        if not self._proxies:
            return None

        for _ in range(len(self._proxies)):
            self._index = (self._index + 1) % len(self._proxies)
            proxy = self._proxies[self._index]
            if not domain or not self._is_on_cooldown(proxy, domain):
                return proxy

        if self._raise_on_exhausted:
            raise RuntimeError(
                f"All {len(self._proxies)} proxies are on cooldown for domain '{domain}'"
            )
        logger.warning("All proxies on cooldown for domain '%s', returning None (real IP may be exposed)", domain)
        return None

    def mark_failed(self, proxy: str, domain: str = '_global') -> None:
        """Mark a proxy as failed for a specific domain.

        Args:
            proxy: The proxy URL that failed
            domain: The domain it failed on. '_global' for unknown domain.
        """
        if proxy:
            if proxy not in self._failed:
                self._failed[proxy] = {}
            self._failed[proxy][domain] = time.time()

    def reset(self) -> None:
        """Clear all failure records."""
        self._failed.clear()

    @property
    def count(self) -> int:
        """Number of proxies in the pool."""
        return len(self._proxies)

    def __repr__(self) -> str:
        return 'ProxyPool(count=%d, failed_domains=%d)' % (
            self.count, sum(len(v) for v in self._failed.values()))
