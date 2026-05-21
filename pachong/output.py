"""Output writers: batched Excel, JSONL, SQLite, CSV, JSON.

Optimized with:
- In-memory workbook caching for Excel
- Configurable flush size
- Better error handling with logging
- Support for CSV and JSON output formats
- SQLite table name injection prevention
"""

from __future__ import annotations

import atexit
import csv
import json
import logging
import os
import re
import sqlite3
import weakref
from datetime import datetime
from typing import Any, Dict, List, Optional

import openpyxl

logger = logging.getLogger("pachong.output")

DEFAULT_EXCEL_FLUSH_SIZE = 50

# Valid table name pattern (alphanumeric + underscore, must start with letter or underscore)
_VALID_TABLE_NAME_PATTERN = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _sanitize_table_name(platform: str) -> str:
    """Sanitize platform name for use as SQLite table name.

    Args:
        platform: Platform name

    Returns:
        Sanitized table name safe for SQL

    Raises:
        ValueError: If the sanitized name is empty or invalid
    """
    # Remove invalid characters
    sanitized = re.sub(r"[^a-zA-Z0-9_]", "_", platform)

    # Ensure starts with letter or underscore
    if sanitized and sanitized[0].isdigit():
        sanitized = "_" + sanitized

    # Validate the result
    if not sanitized or not _VALID_TABLE_NAME_PATTERN.match(sanitized):
        raise ValueError(f"Invalid table name derived from platform: {platform!r}")

    return sanitized


def _cleanup_on_exit(writer_ref: weakref.ref) -> None:
    """Cleanup function called on interpreter shutdown."""
    writer = writer_ref()
    if writer is not None:
        try:
            writer.close()
        except Exception:
            pass


class OutputWriter:
    """Manages saving results to Excel, JSONL, SQLite, CSV, and JSON.

    Features:
    - Batched Excel writes: buffers rows and flushes every EXCEL_FLUSH_SIZE rows
      to reduce disk I/O from O(n) to O(n/50).
    - In-memory workbook caching: keeps workbook objects in memory between flushes.
    - JSONL append: one write per result (streaming-friendly).
    - SQLite upsert with deduplication.
    - CSV output: standard comma-separated values.
    - JSON output: complete JSON array per keyword.
    - Safe resource cleanup with atexit handler.
    """

    def __init__(
        self,
        output_dir: str,
        formats: List[str],
        excel_flush_size: int = DEFAULT_EXCEL_FLUSH_SIZE,
    ) -> None:
        self.output_dir = output_dir
        self.formats = formats
        self.excel_flush_size = excel_flush_size
        self._closed = False

        # Track already-created directories to avoid repeated os.path.exists
        self._created_dirs: set = set()
        self._ensure_dir(output_dir)

        # Excel write buffers: (platform, keyword) -> list of data dicts
        self._excel_buffer: Dict[tuple, List[Dict]] = {}
        # Cached workbooks: filepath -> (workbook, worksheet, headers)
        self._excel_workbooks: Dict[str, tuple] = {}
        # Track which Excel files already have headers
        self._excel_headers: Dict[str, List[str]] = {}
        # Cached SQLite connection
        self._sqlite_conn: Optional[sqlite3.Connection] = None
        self._sqlite_tables: set = set()
        self._sqlite_pending: int = 0
        # CSV writers cache: filepath -> (file_handle, writer, header_written)
        self._csv_writers: Dict[str, tuple] = {}
        # JSON buffers: (platform, keyword) -> list of data dicts
        self._json_buffer: Dict[tuple, List[Dict]] = {}

        # Register cleanup on exit
        self._cleanup_ref = weakref.ref(self, _cleanup_on_exit)
        atexit.register(_cleanup_on_exit, self._cleanup_ref)

    def _ensure_dir(self, path: str) -> None:
        """Create directory if not already created in this session."""
        if path not in self._created_dirs:
            os.makedirs(path, exist_ok=True)
            self._created_dirs.add(path)

    def __repr__(self) -> str:
        return "OutputWriter(formats=%s, dir=%s)" % (self.formats, self.output_dir)

    def __enter__(self) -> "OutputWriter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.flush()

    def close(self) -> None:
        """Close all open resources safely."""
        if self._closed:
            return

        self._closed = True

        # Flush any pending writes
        try:
            self.flush()
        except Exception as e:
            logger.debug("Error during final flush: %s", e)

        # Close cached workbooks
        for filepath, (wb, ws, headers) in self._excel_workbooks.items():
            try:
                wb.close()
            except Exception as e:
                logger.debug("Failed to close workbook %s: %s", filepath, e)
        self._excel_workbooks.clear()

        # Close SQLite connection
        conn = getattr(self, "_sqlite_conn", None)
        if conn:
            try:
                conn.close()
            except Exception as e:
                logger.debug("Failed to close SQLite connection: %s", e)
            self._sqlite_conn = None

        # Close CSV file handles
        for filepath, (fh, writer, _) in self._csv_writers.items():
            try:
                fh.close()
            except Exception as e:
                logger.debug("Failed to close CSV file %s: %s", filepath, e)
        self._csv_writers.clear()

    def save_result(self, platform: str, keyword: str, data: Dict) -> None:
        """Save a single result to all configured output formats."""
        if self._closed:
            logger.warning("Attempted to save result to closed OutputWriter")
            return

        platform_dir = os.path.join(self.output_dir, platform)
        self._ensure_dir(platform_dir)

        data["_crawled_at"] = datetime.now().isoformat()
        data["_keyword"] = keyword

        if "excel" in self.formats:
            self._buffer_excel(platform_dir, platform, keyword, data)

        if "jsonl" in self.formats:
            self._save_jsonl(platform_dir, platform, keyword, data)

        if "sqlite" in self.formats:
            self._save_sqlite(platform, data)

        if "csv" in self.formats:
            self._save_csv(platform_dir, platform, keyword, data)

        if "json" in self.formats:
            self._buffer_json(platform_dir, platform, keyword, data)

    def flush(self) -> None:
        """Flush all buffered writes to disk and commit SQLite."""
        # Flush Excel buffers
        for (platform, keyword), rows in self._excel_buffer.items():
            if rows:
                platform_dir = os.path.join(self.output_dir, platform)
                self._flush_excel(platform_dir, platform, keyword, rows)
        self._excel_buffer.clear()

        # Flush JSON buffers
        for (platform, keyword), rows in self._json_buffer.items():
            if rows:
                platform_dir = os.path.join(self.output_dir, platform)
                self._flush_json(platform_dir, platform, keyword, rows)
        self._json_buffer.clear()

        # Commit SQLite
        if self._sqlite_conn:
            try:
                self._sqlite_conn.commit()
            except Exception as e:
                logger.error("Failed to commit SQLite: %s", e)
            self._sqlite_pending = 0

        # Close CSV writers (they flush on close)
        for filepath, (fh, writer, _) in self._csv_writers.items():
            try:
                fh.close()
            except Exception as e:
                logger.debug("Failed to close CSV writer %s: %s", filepath, e)
        self._csv_writers.clear()

    def _buffer_excel(
        self, platform_dir: str, platform: str, keyword: str, data: Dict
    ) -> None:
        """Buffer an Excel row. Flushes when buffer reaches excel_flush_size."""
        key = (platform, keyword)
        if key not in self._excel_buffer:
            self._excel_buffer[key] = []
        self._excel_buffer[key].append(data)

        if len(self._excel_buffer[key]) >= self.excel_flush_size:
            self._flush_excel(platform_dir, platform, keyword, self._excel_buffer[key])
            self._excel_buffer[key] = []

    def _get_or_create_workbook(
        self, filepath: str, default_headers: List[str]
    ) -> tuple:
        """Get cached workbook or create new one. Returns (wb, ws, headers).

        Uses in-memory caching to avoid re-reading from disk on each flush.
        """
        # Return cached workbook if available
        if filepath in self._excel_workbooks:
            return self._excel_workbooks[filepath]

        # Create or load workbook
        if not os.path.exists(filepath):
            wb = openpyxl.Workbook()
            ws = wb.active
            for col_idx, header in enumerate(default_headers, 1):
                ws.cell(row=1, column=col_idx, value=header)
            self._excel_headers[filepath] = list(default_headers)
        else:
            wb = openpyxl.load_workbook(filepath)
            ws = wb.active
            if filepath not in self._excel_headers:
                headers = [
                    ws.cell(row=1, column=col).value
                    for col in range(1, ws.max_column + 1)
                    if ws.cell(row=1, column=col).value is not None
                ]
                self._excel_headers[filepath] = headers

        headers = list(self._excel_headers[filepath])
        result = (wb, ws, headers)

        # Cache the workbook
        self._excel_workbooks[filepath] = result

        return result

    def _sync_headers(
        self, ws: Any, headers: List[str], rows: List[Dict], filepath: str
    ) -> List[str]:
        """Add any new columns found in rows to the worksheet header row."""
        new_keys = set()
        for data in rows:
            new_keys.update(data.keys())
        missing = [k for k in new_keys if k not in headers]
        for key in missing:
            col_idx = len(headers) + 1
            ws.cell(row=1, column=col_idx, value=key)
            headers.append(key)
        if missing:
            self._excel_headers[filepath] = headers
        return headers

    @staticmethod
    def _write_rows(
        ws: Any, headers: List[str], rows: List[Dict], start_row: int
    ) -> None:
        """Write data rows to worksheet starting at start_row."""
        for row_idx, data in enumerate(rows, start_row):
            for col_idx, key in enumerate(headers, 1):
                value = data.get(key, "")
                if isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False)
                ws.cell(row=row_idx, column=col_idx, value=value)

    def _flush_excel(
        self, platform_dir: str, platform: str, keyword: str, rows: List[Dict]
    ) -> None:
        """Write buffered rows to Excel file in one operation."""
        if not rows:
            return

        filename = "%s_%s.xlsx" % (platform, keyword)
        filepath = os.path.join(platform_dir, filename)
        default_headers = list(rows[0].keys())

        # Get or create workbook (uses cache)
        wb, ws, headers = self._get_or_create_workbook(filepath, default_headers)
        headers = self._sync_headers(ws, headers, rows, filepath)
        self._write_rows(ws, headers, rows, ws.max_row + 1)

        # Save to disk
        try:
            wb.save(filepath)
        except Exception as e:
            logger.error("Failed to save Excel file %s: %s", filepath, e)
            # Remove from cache to force re-creation on next attempt
            if filepath in self._excel_workbooks:
                del self._excel_workbooks[filepath]

    def _save_jsonl(
        self, platform_dir: str, platform: str, keyword: str, data: Dict
    ) -> None:
        """Append a single result to JSONL file."""
        filename = "%s_%s.jsonl" % (platform, keyword)
        filepath = os.path.join(platform_dir, filename)
        try:
            with open(filepath, "a", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.error("Failed to save JSONL to %s: %s", filepath, e)

    def _save_csv(
        self, platform_dir: str, platform: str, keyword: str, data: Dict
    ) -> None:
        """Save a single result to CSV file."""
        filename = "%s_%s.csv" % (platform, keyword)
        filepath = os.path.join(platform_dir, filename)

        try:
            # Check if we need to write header
            write_header = (
                not os.path.exists(filepath) or filepath not in self._csv_writers
            )

            if filepath not in self._csv_writers:
                fh = open(filepath, "a", newline="", encoding="utf-8")
                fieldnames = list(data.keys())
                writer = csv.DictWriter(
                    fh, fieldnames=fieldnames, extrasaction="ignore"
                )
                self._csv_writers[filepath] = (fh, writer, write_header)

            fh, writer, header_written = self._csv_writers[filepath]

            # Check if we need to update fieldnames
            current_fields = set(writer.fieldnames)
            new_fields = set(data.keys())
            if not new_fields.issubset(current_fields):
                # Need to recreate writer with new fields
                try:
                    fh.close()
                except Exception:
                    logger.warning("Failed to close old CSV handle for %s", filepath)
                all_fields = list(current_fields | new_fields)
                fh = open(filepath, "a", newline="", encoding="utf-8")
                writer = csv.DictWriter(
                    fh, fieldnames=all_fields, extrasaction="ignore"
                )
                self._csv_writers[filepath] = (fh, writer, True)
                write_header = True

            if write_header:
                writer.writeheader()
                self._csv_writers[filepath] = (fh, writer, False)

            writer.writerow(data)

        except Exception as e:
            logger.error("Failed to save CSV to %s: %s", filepath, e)

    def _buffer_json(
        self, platform_dir: str, platform: str, keyword: str, data: Dict
    ) -> None:
        """Buffer a result for JSON output."""
        key = (platform, keyword)
        if key not in self._json_buffer:
            self._json_buffer[key] = []
        self._json_buffer[key].append(data)

        if len(self._json_buffer[key]) >= self.excel_flush_size:
            self._flush_json(platform_dir, platform, keyword, self._json_buffer[key])
            self._json_buffer[key] = []

    def _flush_json(
        self, platform_dir: str, platform: str, keyword: str, rows: List[Dict]
    ) -> None:
        """Write buffered rows to JSON file."""
        if not rows:
            return

        filename = "%s_%s.json" % (platform, keyword)
        filepath = os.path.join(platform_dir, filename)

        try:
            # Load existing data if file exists
            existing_data = []
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    try:
                        existing_data = json.load(f)
                    except json.JSONDecodeError:
                        existing_data = []

            # Append new data
            existing_data.extend(rows)

            # Write back
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(existing_data, f, indent=2, ensure_ascii=False)

        except Exception as e:
            logger.error("Failed to save JSON to %s: %s", filepath, e)

    def _save_sqlite(self, platform: str, data: Dict) -> None:
        """Save result to SQLite with deduplication.

        Uses sanitized table names to prevent SQL injection.
        """
        if not self._sqlite_conn:
            db_path = os.path.join(self.output_dir, "crawler.db")
            try:
                self._sqlite_conn = sqlite3.connect(db_path)
            except Exception as e:
                logger.error("Failed to connect to SQLite %s: %s", db_path, e)
                return

        try:
            table_name = _sanitize_table_name(platform)
        except ValueError as e:
            logger.error("Invalid platform name for SQLite: %s", e)
            return

        cursor = self._sqlite_conn.cursor()

        if table_name not in self._sqlite_tables:
            try:
                # Table name is validated by _sanitize_table_name
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS %s (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        url TEXT UNIQUE,
                        data TEXT,
                        crawled_at TEXT
                    )
                """
                    % table_name
                )
                self._sqlite_tables.add(table_name)
            except Exception as e:
                logger.error("Failed to create SQLite table %s: %s", table_name, e)
                return

        url = data.get("url")
        if url:
            try:
                cursor.execute("SELECT id FROM %s WHERE url = ?" % table_name, (url,))
                if cursor.fetchone():
                    return
            except Exception as e:
                logger.error("Failed to check SQLite dedup: %s", e)
                return

        try:
            cursor.execute(
                "INSERT INTO %s (url, data, crawled_at) VALUES (?, ?, ?)" % table_name,
                (url, json.dumps(data, ensure_ascii=False), data["_crawled_at"]),
            )
            self._sqlite_pending += 1
            if self._sqlite_pending >= self.excel_flush_size:
                self._sqlite_conn.commit()
                self._sqlite_pending = 0
        except Exception as e:
            logger.error("Failed to insert into SQLite: %s", e)
