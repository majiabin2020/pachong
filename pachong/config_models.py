"""Typed configuration models for Pachong crawler.

Provides dataclass-based configuration with validation, defaults, and IDE support.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class OutputConfig:
    """Output configuration.

    Attributes:
        output_dir: Directory to save output files
        formats: List of output formats ('excel', 'jsonl', 'sqlite', 'csv', 'json')
        excel_flush_size: Number of rows to buffer before flushing Excel
    """

    output_dir: str = "./output"
    formats: List[str] = field(default_factory=lambda: ["excel"])
    excel_flush_size: int = 50

    VALID_FORMATS = {"excel", "jsonl", "sqlite", "csv", "json"}

    def __post_init__(self) -> None:
        """Validate configuration."""
        # Validate formats
        for fmt in self.formats:
            if fmt not in self.VALID_FORMATS:
                raise ValueError(
                    f"Unknown output format: '{fmt}'. Valid: {self.VALID_FORMATS}"
                )

        # Validate flush size
        if self.excel_flush_size < 1:
            raise ValueError("excel_flush_size must be >= 1")


@dataclass
class PachongConfig:
    """Main crawler configuration.

    Attributes:
        min_delay: Minimum delay between requests (seconds)
        max_delay: Maximum delay between requests (seconds)
        max_retries: Maximum number of retry attempts
        use_stealth: Whether to use StealthyFetcher
        respect_robots: Whether to respect robots.txt
        chrome_path: Optional path to Chrome executable
        cookie_pool: List of cookie strings
        proxies: List of proxy URLs
        custom_proxy_getter: Optional callable that returns proxy URLs
        log_level: Logging level ('DEBUG', 'INFO', 'WARNING', 'ERROR')
        output: Output configuration
        keyword_concurrency: Number of keywords to process concurrently
    """

    min_delay: float = 5.0
    max_delay: float = 15.0
    max_retries: int = 3
    use_stealth: bool = True
    respect_robots: bool = True
    chrome_path: Optional[str] = None
    cookie_pool: List[str] = field(default_factory=list)
    proxies: List[str] = field(default_factory=list)
    custom_proxy_getter: Optional[Callable[[], str]] = None
    log_level: str = "INFO"
    output: OutputConfig = field(default_factory=OutputConfig)
    keyword_concurrency: int = 1

    VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}

    def __post_init__(self) -> None:
        """Validate and normalize configuration."""
        # Swap delays if min > max
        if self.min_delay > self.max_delay:
            self.min_delay, self.max_delay = self.max_delay, self.min_delay

        # Ensure max_retries >= 1
        if self.max_retries < 1:
            self.max_retries = 1

        # Validate log level
        if self.log_level.upper() not in self.VALID_LOG_LEVELS:
            raise ValueError(
                f"Unknown log level: '{self.log_level}'. Valid: {self.VALID_LOG_LEVELS}"
            )
        self.log_level = self.log_level.upper()

        # Validate delays
        if self.min_delay < 0:
            raise ValueError("min_delay must be >= 0")
        if self.max_delay < 0:
            raise ValueError("max_delay must be >= 0")

        # Validate concurrency
        if self.keyword_concurrency < 1:
            raise ValueError("keyword_concurrency must be >= 1")

        # Convert OutputConfig if dict provided
        if isinstance(self.output, dict):
            self.output = OutputConfig(**self.output)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PachongConfig":
        """Create config from a dictionary.

        Args:
            data: Configuration dictionary

        Returns:
            PachongConfig instance
        """
        # Handle nested output config
        output_data = data.pop("output", None)
        if output_data and isinstance(output_data, dict):
            data["output"] = OutputConfig(**output_data)

        return cls(**data)

    @classmethod
    def from_file(cls, filepath: str) -> "PachongConfig":
        """Load config from a JSON, YAML, or TOML file.

        Args:
            filepath: Path to configuration file

        Returns:
            PachongConfig instance

        Raises:
            ValueError: If file format is not supported
            FileNotFoundError: If file does not exist
        """
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Config file not found: {filepath}")

        ext = os.path.splitext(filepath)[1].lower()

        if ext == ".json":
            import json

            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        elif ext in (".yaml", ".yml"):
            try:
                import yaml

                with open(filepath, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f)
            except ImportError:
                raise ImportError(
                    "PyYAML is required for YAML config: pip install pyyaml"
                )
        elif ext == ".toml":
            try:
                import tomllib

                with open(filepath, "rb") as f:
                    data = tomllib.load(f)
            except ImportError:
                # Python 3.11+ has tomllib built-in
                raise ImportError("tomllib is required for TOML config (Python 3.11+)")
        else:
            raise ValueError(
                f"Unsupported config format: '{ext}'. Use .json, .yaml, or .toml"
            )

        return cls.from_dict(data)

    def to_dict(self) -> Dict[str, Any]:
        """Convert config to dictionary.

        Returns:
            Configuration dictionary
        """
        result = {
            "min_delay": self.min_delay,
            "max_delay": self.max_delay,
            "max_retries": self.max_retries,
            "use_stealth": self.use_stealth,
            "respect_robots": self.respect_robots,
            "chrome_path": self.chrome_path,
            "cookie_pool": self.cookie_pool,
            "proxies": self.proxies,
            "log_level": self.log_level,
            "keyword_concurrency": self.keyword_concurrency,
            "output": {
                "output_dir": self.output.output_dir,
                "formats": self.output.formats,
                "excel_flush_size": self.output.excel_flush_size,
            },
        }

        # Don't include custom_proxy_getter in dict (not serializable)
        if self.custom_proxy_getter:
            result["custom_proxy_getter"] = self.custom_proxy_getter

        return result

    def merge(self, overrides: Dict[str, Any]) -> "PachongConfig":
        """Create a new config with overrides applied.

        Args:
            overrides: Dictionary of overrides

        Returns:
            New PachongConfig with overrides applied
        """
        current = self.to_dict()

        # Handle nested output config
        if "output" in overrides and isinstance(overrides["output"], dict):
            current["output"].update(overrides["output"])
            overrides = {k: v for k, v in overrides.items() if k != "output"}

        current.update(overrides)
        return PachongConfig.from_dict(current)


# Legacy config support
DEFAULT_CONFIG: Dict[str, Any] = {
    "min_delay": 5,
    "max_delay": 15,
    "max_retries": 3,
    "use_stealth": True,
    "respect_robots": True,
    "chrome_path": None,
    "cookie_pool": [],
    "proxies": [],
    "custom_proxy_getter": None,
    "log_level": "INFO",
    "keyword_concurrency": 1,
    "output": {
        "output_dir": "./output",
        "formats": ["excel"],
    },
}
