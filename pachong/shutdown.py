"""Graceful shutdown and signal handling for Pachong crawler.

Provides signal handlers that flush output buffers and save checkpoint state
when the crawler is interrupted.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from typing import Any, Callable, List, Optional

logger = logging.getLogger("pachong.shutdown")


class GracefulShutdown:
    """Manages graceful shutdown with signal handling.

    Features:
    - SIGINT/SIGTERM handling
    - Flush output buffers on shutdown
    - Save checkpoint state
    - Configurable shutdown callbacks

    Usage:
        shutdown = GracefulShutdown()
        shutdown.register(crawler.close)
        shutdown.register(checkpoint.save)
        shutdown.install()

        # ... run crawler ...

        shutdown.uninstall()
    """

    def __init__(self) -> None:
        self._callbacks: List[Callable[[], Any]] = []
        self._original_handlers: dict = {}
        self._installed = False
        self._shutting_down = False

    def register(self, callback: Callable[[], Any]) -> None:
        """Register a shutdown callback.

        Args:
            callback: Callable to invoke on shutdown (can be async)
        """
        if callback not in self._callbacks:
            self._callbacks.append(callback)

    def unregister(self, callback: Callable[[], Any]) -> None:
        """Unregister a shutdown callback.

        Args:
            callback: Previously registered callback
        """
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    def install(self) -> None:
        """Install signal handlers for graceful shutdown."""
        if self._installed:
            return

        # Store original handlers
        if sys.platform != "win32":
            # Unix: handle SIGINT and SIGTERM
            self._original_handlers[signal.SIGINT] = signal.signal(
                signal.SIGINT, self._signal_handler
            )
            self._original_handlers[signal.SIGTERM] = signal.signal(
                signal.SIGTERM, self._signal_handler
            )
        else:
            # Windows: only SIGINT (Ctrl+C)
            self._original_handlers[signal.SIGINT] = signal.signal(
                signal.SIGINT, self._signal_handler
            )

        self._installed = True
        logger.debug("Graceful shutdown handlers installed")

    def uninstall(self) -> None:
        """Restore original signal handlers."""
        if not self._installed:
            return

        for sig, handler in self._original_handlers.items():
            signal.signal(sig, handler)

        self._original_handlers.clear()
        self._installed = False
        logger.debug("Graceful shutdown handlers uninstalled")

    def _signal_handler(self, signum: int, frame: Any) -> None:
        """Handle shutdown signal."""
        if self._shutting_down:
            # Already shutting down, force exit
            logger.warning("Forced exit requested")
            sys.exit(1)

        self._shutting_down = True
        sig_name = signal.Signals(signum).name
        logger.info("Received %s, shutting down gracefully...", sig_name)

        # Run callbacks
        self._run_callbacks()

        # Restore original handler and re-raise
        self.uninstall()
        raise SystemExit(0)

    def _run_callbacks(self) -> None:
        """Run all registered shutdown callbacks."""
        for callback in self._callbacks:
            try:
                if asyncio.iscoroutinefunction(callback):
                    # Async callback - run in a separate thread with timeout
                    # to ensure completion before process exit
                    try:
                        loop = asyncio.get_event_loop()
                        if loop.is_running():
                            # Can't await in signal handler with running loop;
                            # run in a new thread with its own event loop
                            import concurrent.futures
                            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                                future = executor.submit(asyncio.run, callback())
                                future.result(timeout=10)
                        else:
                            loop.run_until_complete(callback())
                    except Exception as e:
                        logger.error("Failed to run async shutdown callback: %s", e)
                else:
                    # Sync callback
                    callback()
            except Exception as e:
                logger.error("Error in shutdown callback: %s", e)

    @property
    def is_shutting_down(self) -> bool:
        """Whether shutdown has been initiated."""
        return self._shutting_down

    def __enter__(self) -> "GracefulShutdown":
        self.install()
        return self

    def __exit__(self, *args: Any) -> None:
        self.uninstall()


class GracefulShutdownAsync:
    """Async context manager for graceful shutdown.

    Usage:
        async with GracefulShutdownAsync() as shutdown:
            shutdown.register(crawler.close)
            shutdown.register(checkpoint.save)
            # ... run crawler ...
    """

    def __init__(self) -> None:
        self._shutdown = GracefulShutdown()
        self._tasks: List[asyncio.Task] = []

    def register(self, callback: Callable[[], Any]) -> None:
        """Register a shutdown callback."""
        self._shutdown.register(callback)

    async def __aenter__(self) -> "GracefulShutdownAsync":
        self._shutdown.install()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        # Cancel any pending tasks
        for task in self._tasks:
            if not task.done():
                task.cancel()

        # Run callbacks
        self._shutdown._run_callbacks()

        # Uninstall handlers
        self._shutdown.uninstall()

    @property
    def is_shutting_down(self) -> bool:
        """Whether shutdown has been initiated."""
        return self._shutdown.is_shutting_down


def setup_signal_handlers(
    on_shutdown: Optional[Callable[[], Any]] = None,
    flush_output: bool = True,
) -> GracefulShutdown:
    """Convenience function to setup signal handlers.

    Args:
        on_shutdown: Optional additional callback
        flush_output: Whether to flush stdout/stderr on shutdown

    Returns:
        GracefulShutdown instance
    """
    shutdown = GracefulShutdown()

    if flush_output:
        shutdown.register(lambda: sys.stdout.flush())
        shutdown.register(lambda: sys.stderr.flush())

    if on_shutdown:
        shutdown.register(on_shutdown)

    shutdown.install()
    return shutdown
