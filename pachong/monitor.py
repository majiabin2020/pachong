"""Crawler monitoring and alerting module.

This module provides monitoring capabilities including:
- Real-time crawl statistics
- Error rate tracking
- Performance metrics
- Alert notifications (email, webhook, log)
- Dashboard data export

Usage:
    from pachong.monitor import CrawlMonitor

    monitor = CrawlMonitor()
    monitor.start()

    # In your crawler
    monitor.record_request('xiaohongshu', success=True, duration=1.5)
    monitor.record_error('douyin', 'Connection timeout')

    # Get statistics
    stats = monitor.get_stats()
"""

from __future__ import annotations

import asyncio
import json
import logging
import smtplib
import time
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Any, Callable, Dict, List, Optional, Set
from pathlib import Path

logger = logging.getLogger("pachong.monitor")


@dataclass
class RequestMetrics:
    """Metrics for a single request."""

    platform: str
    url: str
    success: bool
    duration: float
    timestamp: float = field(default_factory=time.time)
    status_code: Optional[int] = None
    error: Optional[str] = None
    result_count: int = 0


@dataclass
class PlatformStats:
    """Aggregated statistics for a platform."""

    platform: str
    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    total_duration: float = 0.0
    total_results: int = 0
    errors: Dict[str, int] = field(default_factory=dict)
    last_request_time: Optional[float] = None
    start_time: float = field(default_factory=time.time)

    @property
    def success_rate(self) -> float:
        """Calculate success rate."""
        if self.total_requests == 0:
            return 0.0
        return self.successful_requests / self.total_requests

    @property
    def avg_duration(self) -> float:
        """Calculate average request duration."""
        if self.total_requests == 0:
            return 0.0
        return self.total_duration / self.total_requests

    @property
    def requests_per_minute(self) -> float:
        """Calculate requests per minute."""
        elapsed = time.time() - self.start_time
        if elapsed == 0:
            return 0.0
        return (self.total_requests / elapsed) * 60

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        data = asdict(self)
        data["success_rate"] = self.success_rate
        data["avg_duration"] = self.avg_duration
        data["requests_per_minute"] = self.requests_per_minute
        return data


@dataclass
class AlertRule:
    """Alert rule configuration."""

    name: str
    condition: str  # 'error_rate', 'avg_duration', 'total_errors', 'success_rate'
    threshold: float
    platform: Optional[str] = None  # None means all platforms
    cooldown: int = 300  # Minimum seconds between alerts
    enabled: bool = True
    last_triggered: float = 0.0


@dataclass
class Alert:
    """Alert instance."""

    rule_name: str
    platform: str
    message: str
    value: float
    threshold: float
    timestamp: float = field(default_factory=time.time)


class AlertNotifier:
    """Base class for alert notifiers."""

    async def send(self, alert: Alert) -> None:
        """Send alert notification."""
        raise NotImplementedError


class LogNotifier(AlertNotifier):
    """Log-based alert notifier."""

    async def send(self, alert: Alert) -> None:
        """Log alert."""
        logger.warning(
            "[ALERT] %s: %s (value=%.2f, threshold=%.2f)",
            alert.rule_name,
            alert.message,
            alert.value,
            alert.threshold,
        )


class EmailNotifier(AlertNotifier):
    """Email-based alert notifier."""

    def __init__(
        self,
        smtp_host: str,
        smtp_port: int,
        username: str,
        password: str,
        recipients: List[str],
        use_tls: bool = True,
    ) -> None:
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.username = username
        self.password = password
        self.recipients = recipients
        self.use_tls = use_tls

    async def send(self, alert: Alert) -> None:
        """Send email alert."""
        try:
            msg = MIMEMultipart()
            msg["From"] = self.username
            msg["To"] = ", ".join(self.recipients)
            msg["Subject"] = f"[Pachong Alert] {alert.rule_name}"

            body = f"""
            Alert: {alert.rule_name}
            Platform: {alert.platform}
            Message: {alert.message}
            Value: {alert.value:.2f}
            Threshold: {alert.threshold:.2f}
            Time: {datetime.fromtimestamp(alert.timestamp).isoformat()}
            """

            msg.attach(MIMEText(body, "plain"))

            with smtplib.SMTP(self.smtp_host, self.smtp_port) as server:
                if self.use_tls:
                    server.starttls()
                server.login(self.username, self.password)
                server.send_message(msg)

            logger.info("Alert email sent: %s", alert.rule_name)

        except Exception as e:
            logger.error("Failed to send alert email: %s", e)


class WebhookNotifier(AlertNotifier):
    """Webhook-based alert notifier."""

    def __init__(self, webhook_url: str) -> None:
        self.webhook_url = webhook_url

    async def send(self, alert: Alert) -> None:
        """Send webhook alert."""
        try:
            import aiohttp

            payload = {
                "rule_name": alert.rule_name,
                "platform": alert.platform,
                "message": alert.message,
                "value": alert.value,
                "threshold": alert.threshold,
                "timestamp": alert.timestamp,
            }

            async with aiohttp.ClientSession() as session:
                async with session.post(self.webhook_url, json=payload) as resp:
                    if resp.status == 200:
                        logger.info("Alert webhook sent: %s", alert.rule_name)
                    else:
                        logger.error("Webhook returned status %d", resp.status)

        except Exception as e:
            logger.error("Failed to send webhook alert: %s", e)


class CrawlMonitor:
    """Crawler monitoring and alerting system.

    Features:
    - Track request metrics per platform
    - Calculate success rates, error rates, durations
    - Configurable alert rules
    - Multiple notification channels
    - Export stats for dashboards

    Usage:
        monitor = CrawlMonitor()
        monitor.add_alert_rule(AlertRule(
            name='high_error_rate',
            condition='error_rate',
            threshold=0.5,
            platform='xiaohongshu',
        ))
        monitor.add_notifier(LogNotifier())

        # Record metrics
        monitor.record_request('xiaohongshu', success=True, duration=1.5)
    """

    def __init__(
        self,
        *,
        window_size: int = 3600,
        check_interval: float = 60.0,
        enable_auto_check: bool = True,
    ) -> None:
        """Initialize monitor.

        Args:
            window_size: Time window in seconds for statistics
            check_interval: How often to check alert rules in seconds
            enable_auto_check: Whether to automatically check alerts
        """
        self.window_size = window_size
        self.check_interval = check_interval
        self.enable_auto_check = enable_auto_check

        self._platform_stats: Dict[str, PlatformStats] = defaultdict(
            lambda: PlatformStats(platform="")
        )
        self._recent_requests: List[RequestMetrics] = []
        self._alert_rules: List[AlertRule] = []
        self._notifiers: List[AlertNotifier] = []
        self._alerts: List[Alert] = []

        self._running = False
        self._check_task: Optional[asyncio.Task] = None

    def start(self) -> None:
        """Start the monitor."""
        self._running = True

        if self.enable_auto_check:
            self._check_task = asyncio.create_task(self._alert_check_loop())

        logger.info("CrawlMonitor started")

    def stop(self) -> None:
        """Stop the monitor."""
        self._running = False

        if self._check_task:
            self._check_task.cancel()
            self._check_task = None

        logger.info("CrawlMonitor stopped")

    def record_request(
        self,
        platform: str,
        *,
        success: bool,
        duration: float,
        url: str = "",
        status_code: Optional[int] = None,
        error: Optional[str] = None,
        result_count: int = 0,
    ) -> None:
        """Record a request metric.

        Args:
            platform: Platform name
            success: Whether the request was successful
            duration: Request duration in seconds
            url: Request URL
            status_code: HTTP status code
            error: Error message if failed
            result_count: Number of results from this request
        """
        metrics = RequestMetrics(
            platform=platform,
            url=url,
            success=success,
            duration=duration,
            status_code=status_code,
            error=error,
            result_count=result_count,
        )

        self._recent_requests.append(metrics)

        # Update platform stats
        stats = self._platform_stats[platform]
        stats.platform = platform
        stats.total_requests += 1
        stats.total_duration += duration
        stats.total_results += result_count
        stats.last_request_time = metrics.timestamp

        if success:
            stats.successful_requests += 1
        else:
            stats.failed_requests += 1
            if error:
                stats.errors[error] = stats.errors.get(error, 0) + 1

        # Cleanup old metrics
        self._cleanup_old_metrics()

    def record_error(self, platform: str, error: str) -> None:
        """Record an error.

        Args:
            platform: Platform name
            error: Error message
        """
        stats = self._platform_stats[platform]
        stats.platform = platform
        stats.errors[error] = stats.errors.get(error, 0) + 1

    def add_alert_rule(self, rule: AlertRule) -> None:
        """Add an alert rule.

        Args:
            rule: AlertRule configuration
        """
        self._alert_rules.append(rule)
        logger.info("Added alert rule: %s", rule.name)

    def add_notifier(self, notifier: AlertNotifier) -> None:
        """Add an alert notifier.

        Args:
            notifier: AlertNotifier instance
        """
        self._notifiers.append(notifier)

    def get_stats(self, platform: Optional[str] = None) -> Dict[str, Any]:
        """Get statistics.

        Args:
            platform: Optional platform name. If None, returns all platforms.

        Returns:
            Statistics dict
        """
        self._cleanup_old_metrics()

        if platform:
            stats = self._platform_stats.get(platform)
            if stats:
                return stats.to_dict()
            return {}

        return {
            "platforms": {
                name: stats.to_dict() for name, stats in self._platform_stats.items()
            },
            "total_requests": sum(
                s.total_requests for s in self._platform_stats.values()
            ),
            "total_successful": sum(
                s.successful_requests for s in self._platform_stats.values()
            ),
            "total_failed": sum(
                s.failed_requests for s in self._platform_stats.values()
            ),
            "total_results": sum(
                s.total_results for s in self._platform_stats.values()
            ),
            "recent_alerts": [asdict(a) for a in self._alerts[-10:]],
        }

    def get_platform_stats(self) -> Dict[str, PlatformStats]:
        """Get stats for all platforms."""
        return dict(self._platform_stats)

    def get_recent_alerts(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent alerts.

        Args:
            limit: Maximum number of alerts to return

        Returns:
            List of alert dicts
        """
        return [asdict(a) for a in self._alerts[-limit:]]

    def export_stats(self, filepath: str) -> None:
        """Export statistics to JSON file.

        Args:
            filepath: Path to save JSON file
        """
        stats = self.get_stats()

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2, ensure_ascii=False)

        logger.info("Stats exported to: %s", filepath)

    async def _alert_check_loop(self) -> None:
        """Periodically check alert rules."""
        while self._running:
            try:
                await self._check_alert_rules()
            except Exception as e:
                logger.error("Error checking alert rules: %s", e)

            await asyncio.sleep(self.check_interval)

    async def _check_alert_rules(self) -> None:
        """Check all alert rules."""
        current_time = time.time()

        for rule in self._alert_rules:
            if not rule.enabled:
                continue

            # Check cooldown
            if current_time - rule.last_triggered < rule.cooldown:
                continue

            # Get platforms to check
            platforms = (
                [rule.platform] if rule.platform else list(self._platform_stats.keys())
            )

            for platform in platforms:
                stats = self._platform_stats.get(platform)
                if not stats or stats.total_requests == 0:
                    continue

                alert = self._evaluate_rule(rule, stats)
                if alert:
                    rule.last_triggered = current_time
                    self._alerts.append(alert)
                    await self._send_alert(alert)

    def _evaluate_rule(self, rule: AlertRule, stats: PlatformStats) -> Optional[Alert]:
        """Evaluate an alert rule against platform stats."""
        value = 0.0

        if rule.condition == "error_rate":
            if stats.total_requests == 0:
                return None
            value = stats.failed_requests / stats.total_requests

        elif rule.condition == "success_rate":
            value = stats.success_rate

        elif rule.condition == "avg_duration":
            value = stats.avg_duration

        elif rule.condition == "total_errors":
            value = stats.failed_requests

        elif rule.condition == "requests_per_minute":
            value = stats.requests_per_minute

        else:
            logger.warning("Unknown alert condition: %s", rule.condition)
            return None

        # Check threshold
        if rule.condition in (
            "error_rate",
            "avg_duration",
            "total_errors",
            "requests_per_minute",
        ):
            triggered = value > rule.threshold
        elif rule.condition == "success_rate":
            triggered = value < rule.threshold
        else:
            return None

        if triggered:
            return Alert(
                rule_name=rule.name,
                platform=stats.platform,
                message=f"{rule.condition} alert: {value:.2f} (threshold: {rule.threshold:.2f})",
                value=value,
                threshold=rule.threshold,
            )

        return None

    async def _send_alert(self, alert: Alert) -> None:
        """Send alert to all notifiers."""
        for notifier in self._notifiers:
            try:
                await notifier.send(alert)
            except Exception as e:
                logger.error(
                    "Failed to send alert via %s: %s", type(notifier).__name__, e
                )

    def _cleanup_old_metrics(self) -> None:
        """Remove metrics older than window_size."""
        cutoff = time.time() - self.window_size
        self._recent_requests = [
            m for m in self._recent_requests if m.timestamp > cutoff
        ]


class CrawlProgressTracker:
    """Track crawl progress with real-time updates.

    Usage:
        tracker = CrawlProgressTracker(total_keywords=10, platform='xiaohongshu')
        tracker.start()

        # Update progress
        tracker.on_keyword_complete('AI', results=50)
        tracker.on_keyword_complete('Python', results=30)

        # Get progress
        progress = tracker.get_progress()
    """

    def __init__(
        self,
        total_keywords: int,
        platform: str,
        on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        """Initialize progress tracker.

        Args:
            total_keywords: Total number of keywords to process
            platform: Platform name
            on_update: Optional callback for progress updates
        """
        self.total_keywords = total_keywords
        self.platform = platform
        self.on_update = on_update

        self._completed_keywords: List[str] = []
        self._failed_keywords: List[str] = []
        self._total_results: int = 0
        self._start_time: Optional[float] = None
        self._keyword_times: Dict[str, float] = {}

    def start(self) -> None:
        """Start tracking."""
        self._start_time = time.time()

    def on_keyword_start(self, keyword: str) -> None:
        """Called when a keyword starts processing."""
        self._keyword_times[keyword] = time.time()

    def on_keyword_complete(self, keyword: str, results: int = 0) -> None:
        """Called when a keyword completes successfully."""
        if keyword not in self._completed_keywords:
            self._completed_keywords.append(keyword)
            self._total_results += results

        self._notify_update()

    def on_keyword_failed(self, keyword: str, error: str = "") -> None:
        """Called when a keyword fails."""
        if keyword not in self._failed_keywords:
            self._failed_keywords.append(keyword)

        self._notify_update()

    def get_progress(self) -> Dict[str, Any]:
        """Get current progress."""
        completed = len(self._completed_keywords)
        failed = len(self._failed_keywords)
        total = self.total_keywords

        elapsed = time.time() - self._start_time if self._start_time else 0
        remaining = 0

        if completed > 0 and elapsed > 0:
            avg_time = elapsed / completed
            remaining = avg_time * (total - completed - failed)

        return {
            "platform": self.platform,
            "total_keywords": total,
            "completed": completed,
            "failed": failed,
            "pending": total - completed - failed,
            "progress": (completed + failed) / total if total > 0 else 0,
            "total_results": self._total_results,
            "elapsed": elapsed,
            "estimated_remaining": remaining,
            "keywords_per_minute": (completed / elapsed * 60) if elapsed > 0 else 0,
            "completed_keywords": self._completed_keywords,
            "failed_keywords": self._failed_keywords,
        }

    def _notify_update(self) -> None:
        """Notify update callback."""
        if self.on_update:
            self.on_update(self.get_progress())


# Default monitor instance
_default_monitor: Optional[CrawlMonitor] = None


def get_monitor() -> CrawlMonitor:
    """Get or create the default monitor instance."""
    global _default_monitor
    if _default_monitor is None:
        _default_monitor = CrawlMonitor()
    return _default_monitor


def record_request(platform: str, success: bool, duration: float, **kwargs) -> None:
    """Convenience function to record a request."""
    get_monitor().record_request(platform, success=success, duration=duration, **kwargs)


def get_stats(platform: Optional[str] = None) -> Dict[str, Any]:
    """Convenience function to get stats."""
    return get_monitor().get_stats(platform)
