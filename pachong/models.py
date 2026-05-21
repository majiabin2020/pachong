"""Data models for crawl results."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import List, Optional


@dataclass
class CrawlResult:
    """Base crawl result with common fields."""
    url: str
    keyword: str
    platform: str
    crawled_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict:
        """Convert dataclass to plain dict."""
        return asdict(self)


@dataclass
class VideoResult(CrawlResult):
    """Video platform result (Douyin, Kuaishou, Bilibili)."""
    title: str = ''
    author: str = ''
    description: str = ''
    video_id: Optional[str] = None
    like_count: str = ''
    comment_count: str = ''
    collect_count: str = ''
    play_count: str = ''
    publish_time: str = ''
    tags: List[str] = field(default_factory=list)
    # Bilibili-specific
    aid: Optional[str] = None
    bvid: Optional[str] = None
    mid: Optional[str] = None
    duration: str = ''
    pic: str = ''


@dataclass
class NoteResult(CrawlResult):
    """Xiaohongshu note result."""
    title: str = ''
    author: str = ''
    content: str = ''
    note_id: Optional[str] = None
    likes: str = ''
    collects: str = ''
    comments: str = ''
    publish_time: str = ''
    tags: List[str] = field(default_factory=list)


@dataclass
class ProductResult(CrawlResult):
    """E-commerce product result (Taobao, JD)."""
    title: str = ''
    item_id: Optional[str] = None
    price: str = ''
    original_price: str = ''
    sales_count: str = ''
    comment_count: str = ''
    shop_name: str = ''
    author_name: str = ''
    location: str = ''
    brand: str = ''
    description_preview: str = ''
    image_urls: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    # JD-specific
    good_rate: str = ''
    shop_id: Optional[str] = None


@dataclass
class ArticleResult(CrawlResult):
    """Article result (WeChat, Zhihu)."""
    title: str = ''
    author: str = ''
    content_preview: str = ''
    publish_date: str = ''
    upvotes: str = ''
    comment_count: str = ''


@dataclass
class PostResult(CrawlResult):
    """Forum post result (Tieba, Weibo)."""
    title: str = ''
    author: str = ''
    content_preview: str = ''
    reply_count: str = ''
    bar_name: str = ''
    publish_time: str = ''
    repost_count: str = ''
    like_count: str = ''
    comment_count: str = ''
