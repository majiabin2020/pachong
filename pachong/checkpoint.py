"""Checkpoint and resume support for crawls.

This module provides functionality to save and restore crawl state,
enabling resumable crawls after interruption.

Features:
- Persist seen URLs to disk (JSON or SQLite)
- Save crawl progress (keywords completed, results found)
- Resume from last checkpoint
- Automatic cleanup of old checkpoints

Usage:
    from pachong.checkpoint import CheckpointManager

    # Create checkpoint manager
    checkpoint = CheckpointManager(platform='xiaohongshu')

    # Load previous state
    checkpoint.load()

    # Get seen URLs for deduplication
    seen_urls = checkpoint.get_seen_urls()

    # Save progress
    checkpoint.add_seen_url(url)
    checkpoint.mark_keyword_complete('AI')
    checkpoint.save()

    # Check if keyword was already processed
    if checkpoint.is_keyword_complete('AI'):
        print('Already processed')
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("pachong.checkpoint")


class CheckpointManager:
    """Manages crawl checkpoints for resumable crawls.

    Supports two storage backends:
    - JSON: Simple, human-readable, good for small to medium crawls
    - SQLite: Better for large crawls, supports efficient queries

    Usage:
        checkpoint = CheckpointManager(platform='xiaohongshu')
        checkpoint.load()
        seen_urls = checkpoint.get_seen_urls()
        # ... crawl ...
        checkpoint.add_seen_url(url)
        checkpoint.save()
    """

    def __init__(
        self,
        platform: str,
        *,
        checkpoint_dir: str = "./checkpoints",
        backend: str = "json",
        auto_save_interval: int = 100,
    ) -> None:
        """Initialize checkpoint manager.

        Args:
            platform: Platform name
            checkpoint_dir: Directory to store checkpoint files
            backend: Storage backend ('json' or 'sqlite')
            auto_save_interval: Auto-save every N URL additions (0 to disable)
        """
        self.platform = platform
        self.checkpoint_dir = checkpoint_dir
        self.backend = backend
        self.auto_save_interval = auto_save_interval

        # In-memory state
        self._seen_urls: Set[str] = set()
        self._completed_keywords: Set[str] = set()
        self._failed_keywords: Set[str] = set()
        self._total_results: int = 0
        self._start_time: float = time.time()
        self._modification_count: int = 0

        # Ensure checkpoint directory exists
        os.makedirs(checkpoint_dir, exist_ok=True)

        # File paths
        if backend == "json":
            self._checkpoint_file = os.path.join(
                checkpoint_dir, f"{platform}_checkpoint.json"
            )
        else:
            self._checkpoint_file = os.path.join(
                checkpoint_dir, f"{platform}_checkpoint.db"
            )

    def load(self) -> bool:
        """Load checkpoint from disk.

        Returns:
            True if checkpoint was loaded successfully, False otherwise
        """
        try:
            if self.backend == "json":
                return self._load_json()
            else:
                return self._load_sqlite()
        except Exception as e:
            logger.warning("Failed to load checkpoint for %s: %s", self.platform, e)
            return False

    def save(self) -> bool:
        """Save checkpoint to disk.

        Returns:
            True if saved successfully, False otherwise
        """
        try:
            if self.backend == "json":
                return self._save_json()
            else:
                return self._save_sqlite()
        except Exception as e:
            logger.error("Failed to save checkpoint for %s: %s", self.platform, e)
            return False

    def get_seen_urls(self) -> Set[str]:
        """Get set of already-crawled URLs."""
        return self._seen_urls.copy()

    def add_seen_url(self, url: str) -> None:
        """Add a URL to the seen set.

        Args:
            url: URL to mark as seen
        """
        self._seen_urls.add(url)
        self._modification_count += 1

        # Auto-save if interval reached
        if (
            self.auto_save_interval > 0
            and self._modification_count >= self.auto_save_interval
        ):
            self.save()
            self._modification_count = 0

    def add_seen_urls(self, urls: Set[str]) -> None:
        """Add multiple URLs to the seen set.

        Args:
            urls: Set of URLs to mark as seen
        """
        self._seen_urls.update(urls)
        self._modification_count += len(urls)

        # Auto-save if interval reached
        if (
            self.auto_save_interval > 0
            and self._modification_count >= self.auto_save_interval
        ):
            self.save()
            self._modification_count = 0

    def is_url_seen(self, url: str) -> bool:
        """Check if a URL has been seen."""
        return url in self._seen_urls

    def mark_keyword_complete(self, keyword: str, results: int = 0) -> None:
        """Mark a keyword as completed.

        Args:
            keyword: Keyword that was processed
            results: Number of results found
        """
        self._completed_keywords.add(keyword)
        self._total_results += results

    def mark_keyword_failed(self, keyword: str) -> None:
        """Mark a keyword as failed.

        Args:
            keyword: Keyword that failed
        """
        self._failed_keywords.add(keyword)

    def is_keyword_complete(self, keyword: str) -> bool:
        """Check if a keyword has been completed."""
        return keyword in self._completed_keywords

    def is_keyword_failed(self, keyword: str) -> bool:
        """Check if a keyword has failed."""
        return keyword in self._failed_keywords

    def get_pending_keywords(self, all_keywords: List[str]) -> List[str]:
        """Get list of keywords that haven't been processed yet.

        Args:
            all_keywords: List of all keywords to process

        Returns:
            List of keywords that need processing
        """
        return [
            kw
            for kw in all_keywords
            if kw not in self._completed_keywords and kw not in self._failed_keywords
        ]

    def get_stats(self) -> Dict[str, Any]:
        """Get checkpoint statistics."""
        return {
            "platform": self.platform,
            "seen_urls_count": len(self._seen_urls),
            "completed_keywords_count": len(self._completed_keywords),
            "failed_keywords_count": len(self._failed_keywords),
            "total_results": self._total_results,
            "elapsed_time": time.time() - self._start_time,
        }

    def clear(self) -> None:
        """Clear all checkpoint data."""
        self._seen_urls.clear()
        self._completed_keywords.clear()
        self._failed_keywords.clear()
        self._total_results = 0
        self._start_time = time.time()
        self._modification_count = 0

        # Remove checkpoint file
        if os.path.exists(self._checkpoint_file):
            os.remove(self._checkpoint_file)
            logger.info("Cleared checkpoint for %s", self.platform)

    def _load_json(self) -> bool:
        """Load checkpoint from JSON file."""
        if not os.path.exists(self._checkpoint_file):
            return False

        with open(self._checkpoint_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        self._seen_urls = set(data.get("seen_urls", []))
        self._completed_keywords = set(data.get("completed_keywords", []))
        self._failed_keywords = set(data.get("failed_keywords", []))
        self._total_results = data.get("total_results", 0)

        logger.info(
            "Loaded checkpoint for %s: %d URLs, %d completed keywords",
            self.platform,
            len(self._seen_urls),
            len(self._completed_keywords),
        )
        return True

    def _save_json(self) -> bool:
        """Save checkpoint to JSON file."""
        data = {
            "platform": self.platform,
            "seen_urls": list(self._seen_urls),
            "completed_keywords": list(self._completed_keywords),
            "failed_keywords": list(self._failed_keywords),
            "total_results": self._total_results,
            "saved_at": time.time(),
        }

        with open(self._checkpoint_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        logger.debug(
            "Saved checkpoint for %s: %d URLs", self.platform, len(self._seen_urls)
        )
        return True

    def _load_sqlite(self) -> bool:
        """Load checkpoint from SQLite database."""
        if not os.path.exists(self._checkpoint_file):
            return False

        conn = sqlite3.connect(self._checkpoint_file)
        try:
            cursor = conn.cursor()

            # Create tables if not exist
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS seen_urls (
                    url TEXT PRIMARY KEY,
                    added_at REAL
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS keywords (
                    keyword TEXT PRIMARY KEY,
                    status TEXT,
                    results INTEGER DEFAULT 0,
                    completed_at REAL
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS stats (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)

            # Load seen URLs
            cursor.execute("SELECT url FROM seen_urls")
            self._seen_urls = {row[0] for row in cursor.fetchall()}

            # Load keywords
            cursor.execute("SELECT keyword, status FROM keywords")
            for keyword, status in cursor.fetchall():
                if status == "completed":
                    self._completed_keywords.add(keyword)
                elif status == "failed":
                    self._failed_keywords.add(keyword)

            # Load stats
            cursor.execute("SELECT value FROM stats WHERE key='total_results'")
            row = cursor.fetchone()
            if row:
                self._total_results = int(row[0])
        finally:
            conn.close()

        logger.info(
            "Loaded checkpoint for %s: %d URLs, %d completed keywords",
            self.platform,
            len(self._seen_urls),
            len(self._completed_keywords),
        )
        return True

    def _save_sqlite(self) -> bool:
        """Save checkpoint to SQLite database."""
        conn = sqlite3.connect(self._checkpoint_file)
        try:
            cursor = conn.cursor()

            # Create tables
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS seen_urls (
                    url TEXT PRIMARY KEY,
                    added_at REAL
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS keywords (
                    keyword TEXT PRIMARY KEY,
                    status TEXT,
                    results INTEGER DEFAULT 0,
                    completed_at REAL
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS stats (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)

            # Insert seen URLs (ignore duplicates)
            for url in self._seen_urls:
                cursor.execute(
                    "INSERT OR IGNORE INTO seen_urls (url, added_at) VALUES (?, ?)",
                    (url, time.time()),
                )

            # Insert keywords
            for keyword in self._completed_keywords:
                cursor.execute(
                    "INSERT OR REPLACE INTO keywords (keyword, status, completed_at) VALUES (?, ?, ?)",
                    (keyword, "completed", time.time()),
                )
            for keyword in self._failed_keywords:
                cursor.execute(
                    "INSERT OR REPLACE INTO keywords (keyword, status, completed_at) VALUES (?, ?, ?)",
                    (keyword, "failed", time.time()),
                )

            # Save stats
            cursor.execute(
                "INSERT OR REPLACE INTO stats (key, value) VALUES (?, ?)",
                ("total_results", str(self._total_results)),
            )

            conn.commit()
        finally:
            conn.close()

        logger.debug(
            "Saved checkpoint for %s: %d URLs", self.platform, len(self._seen_urls)
        )
        return True


def cleanup_old_checkpoints(
    checkpoint_dir: str = "./checkpoints", max_age_days: int = 7
) -> int:
    """Clean up old checkpoint files.

    Args:
        checkpoint_dir: Directory containing checkpoint files
        max_age_days: Maximum age in days

    Returns:
        Number of files removed
    """
    if not os.path.exists(checkpoint_dir):
        return 0

    removed = 0
    cutoff_time = time.time() - (max_age_days * 86400)

    for filename in os.listdir(checkpoint_dir):
        filepath = os.path.join(checkpoint_dir, filename)

        # Skip non-checkpoint files
        if not (
            filename.endswith("_checkpoint.json") or filename.endswith("_checkpoint.db")
        ):
            continue

        # Check file age
        try:
            file_time = os.path.getmtime(filepath)
            if file_time < cutoff_time:
                os.remove(filepath)
                removed += 1
                logger.info("Removed old checkpoint: %s", filepath)
        except Exception as e:
            logger.warning("Failed to remove checkpoint %s: %s", filepath, e)

    return removed
