"""Distributed crawling support with Redis-based task queue.

This module provides distributed crawling capabilities including:
- Redis-based task queue for job distribution
- Worker management and load balancing
- Result aggregation
- Job status monitoring

Requirements:
    pip install redis

Usage:
    # Master node: distribute tasks
    from pachong.distributed import DistributedCrawler
    crawler = DistributedCrawler(redis_url='redis://localhost:6379')
    await crawler.distribute_jobs(['keyword1', 'keyword2'], platform='xiaohongshu')

    # Worker node: process tasks
    from pachong.distributed import Worker
    worker = Worker(redis_url='redis://localhost:6379')
    await worker.start()
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Set
from dataclasses import dataclass, field, asdict
from enum import Enum

logger = logging.getLogger("pachong.distributed")

try:
    import redis.asyncio as aioredis

    HAS_REDIS = True
except ImportError:
    HAS_REDIS = False
    logger.warning(
        "redis package not installed. Distributed features disabled. Install with: pip install redis"
    )


class JobStatus(str, Enum):
    """Job status enum."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class CrawlJob:
    """Represents a single crawl job."""

    job_id: str
    platform: str
    keyword: str
    status: JobStatus = JobStatus.PENDING
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    worker_id: Optional[str] = None
    result_count: int = 0
    error: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 3

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict for JSON serialization."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CrawlJob":
        """Create from dict."""
        data["status"] = JobStatus(data["status"])
        return cls(**data)


@dataclass
class WorkerStats:
    """Worker statistics."""

    worker_id: str
    jobs_completed: int = 0
    jobs_failed: int = 0
    last_heartbeat: float = field(default_factory=time.time)
    current_job: Optional[str] = None
    platform: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return asdict(self)


class DistributedCrawler:
    """Distributed crawler master node.

    Manages job distribution, monitoring, and result aggregation.

    Usage:
        crawler = DistributedCrawler(redis_url='redis://localhost:6379')
        await crawler.distribute_jobs(['AI', 'Python'], platform='bilibili')
        results = await crawler.wait_for_completion()
    """

    def __init__(
        self,
        redis_url: str = "redis://localhost:6379",
        queue_name: str = "pachong:jobs",
        result_queue: str = "pachong:results",
        stats_key: str = "pachong:stats",
    ) -> None:
        """Initialize distributed crawler.

        Args:
            redis_url: Redis connection URL
            queue_name: Name of the job queue
            result_queue: Name of the result queue
            stats_key: Name of the stats hash key
        """
        if not HAS_REDIS:
            raise ImportError("redis package is required for distributed crawling")

        self.redis_url = redis_url
        self.queue_name = queue_name
        self.result_queue = result_queue
        self.stats_key = stats_key
        self._redis: Optional[aioredis.Redis] = None
        self._jobs: Dict[str, CrawlJob] = {}
        self._results: List[Dict[str, Any]] = []

    async def connect(self) -> None:
        """Connect to Redis."""
        if self._redis is None:
            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
            await self._redis.ping()
            logger.info("Connected to Redis: %s", self.redis_url)

    async def close(self) -> None:
        """Close Redis connection."""
        if self._redis:
            await self._redis.close()
            self._redis = None

    async def distribute_jobs(
        self,
        keywords: List[str],
        platform: str,
        *,
        config: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """Distribute crawl jobs to workers.

        Args:
            keywords: List of keywords to crawl
            platform: Platform name
            config: Optional crawler configuration

        Returns:
            List of job IDs
        """
        await self.connect()

        job_ids = []

        for keyword in keywords:
            job_id = str(uuid.uuid4())
            job = CrawlJob(
                job_id=job_id,
                platform=platform,
                keyword=keyword,
            )

            # Store job in Redis
            job_data = json.dumps(job.to_dict())
            await self._redis.lpush(self.queue_name, job_data)

            # Track job locally
            self._jobs[job_id] = job
            job_ids.append(job_id)

            logger.info("Created job %s for %s/%s", job_id, platform, keyword)

        logger.info("Distributed %d jobs to queue", len(job_ids))
        return job_ids

    async def get_job_status(self, job_id: str) -> Optional[CrawlJob]:
        """Get status of a specific job.

        Args:
            job_id: Job ID

        Returns:
            CrawlJob or None if not found
        """
        await self.connect()

        # Check local cache first
        if job_id in self._jobs:
            return self._jobs[job_id]

        # Check Redis
        job_data = await self._redis.hget(f"{self.stats_key}:jobs", job_id)
        if job_data:
            job = CrawlJob.from_dict(json.loads(job_data))
            self._jobs[job_id] = job
            return job

        return None

    async def get_all_jobs(self) -> List[CrawlJob]:
        """Get all jobs and their statuses.

        Returns:
            List of CrawlJob objects
        """
        await self.connect()

        # Get all jobs from Redis
        jobs_data = await self._redis.hgetall(f"{self.stats_key}:jobs")

        jobs = []
        for job_id, job_data in jobs_data.items():
            job = CrawlJob.from_dict(json.loads(job_data))
            self._jobs[job_id] = job
            jobs.append(job)

        return jobs

    async def wait_for_completion(
        self,
        timeout: int = 3600,
        poll_interval: float = 5.0,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> List[Dict[str, Any]]:
        """Wait for all jobs to complete.

        Args:
            timeout: Maximum wait time in seconds
            poll_interval: How often to check status in seconds
            on_progress: Optional callback for progress updates

        Returns:
            List of results
        """
        await self.connect()

        start_time = time.time()
        total_jobs = len(self._jobs)
        completed_jobs = 0

        while time.time() - start_time < timeout:
            # Check job statuses
            jobs = await self.get_all_jobs()

            completed = sum(
                1 for j in jobs if j.status in (JobStatus.COMPLETED, JobStatus.FAILED)
            )
            failed = sum(1 for j in jobs if j.status == JobStatus.FAILED)

            if on_progress and completed != completed_jobs:
                on_progress(
                    {
                        "total": total_jobs,
                        "completed": completed,
                        "failed": failed,
                        "progress": completed / total_jobs if total_jobs > 0 else 0,
                        "elapsed": time.time() - start_time,
                    }
                )
                completed_jobs = completed

            # Check if all jobs are done
            if completed >= total_jobs:
                logger.info("All %d jobs completed (%d failed)", total_jobs, failed)
                break

            await asyncio.sleep(poll_interval)
        else:
            logger.warning(
                "Timeout reached. %d/%d jobs completed", completed_jobs, total_jobs
            )

        # Collect results
        results = await self._collect_results()
        return results

    async def _collect_results(self) -> List[Dict[str, Any]]:
        """Collect all results from the result queue."""
        results = []

        while True:
            result_data = await self._redis.rpop(self.result_queue)
            if not result_data:
                break
            results.append(json.loads(result_data))

        self._results = results
        return results

    async def cancel_all_jobs(self) -> int:
        """Cancel all pending jobs.

        Returns:
            Number of jobs cancelled
        """
        await self.connect()

        cancelled = 0
        jobs = await self.get_all_jobs()

        for job in jobs:
            if job.status == JobStatus.PENDING:
                job.status = JobStatus.CANCELLED
                await self._redis.hset(
                    f"{self.stats_key}:jobs", job.job_id, json.dumps(job.to_dict())
                )
                cancelled += 1

        logger.info("Cancelled %d jobs", cancelled)
        return cancelled

    async def get_queue_length(self) -> int:
        """Get number of pending jobs in queue."""
        await self.connect()
        return await self._redis.llen(self.queue_name)

    async def get_worker_stats(self) -> List[WorkerStats]:
        """Get statistics for all workers."""
        await self.connect()

        workers_data = await self._redis.hgetall(f"{self.stats_key}:workers")

        workers = []
        for worker_id, stats_data in workers_data.items():
            stats = WorkerStats(**json.loads(stats_data))
            workers.append(stats)

        return workers


class Worker:
    """Distributed crawler worker node.

    Processes jobs from the queue and reports results.

    Usage:
        worker = Worker(redis_url='redis://localhost:6379')
        worker.register_handler('xiaohongshu', my_handler)
        await worker.start()
    """

    def __init__(
        self,
        redis_url: str = "redis://localhost:6379",
        queue_name: str = "pachong:jobs",
        result_queue: str = "pachong:results",
        stats_key: str = "pachong:stats",
        worker_id: Optional[str] = None,
    ) -> None:
        """Initialize worker.

        Args:
            redis_url: Redis connection URL
            queue_name: Name of the job queue
            result_queue: Name of the result queue
            stats_key: Name of the stats hash key
            worker_id: Optional worker ID (auto-generated if not provided)
        """
        if not HAS_REDIS:
            raise ImportError("redis package is required for distributed crawling")

        self.redis_url = redis_url
        self.queue_name = queue_name
        self.result_queue = result_queue
        self.stats_key = stats_key
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"

        self._redis: Optional[aioredis.Redis] = None
        self._handlers: Dict[str, Callable] = {}
        self._running = False
        self._stats = WorkerStats(worker_id=self.worker_id)

    def register_handler(self, platform: str, handler: Callable) -> None:
        """Register a handler for a platform.

        Args:
            platform: Platform name
            handler: Async callable that takes (keyword, config) and returns list of results
        """
        self._handlers[platform] = handler
        logger.info("Registered handler for platform: %s", platform)

    async def connect(self) -> None:
        """Connect to Redis."""
        if self._redis is None:
            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
            await self._redis.ping()
            logger.info("Worker %s connected to Redis", self.worker_id)

    async def close(self) -> None:
        """Close Redis connection."""
        if self._redis:
            await self._redis.close()
            self._redis = None

    async def start(self, max_jobs: Optional[int] = None) -> None:
        """Start processing jobs.

        Args:
            max_jobs: Maximum number of jobs to process (None for unlimited)
        """
        await self.connect()

        self._running = True
        jobs_processed = 0

        logger.info("Worker %s started", self.worker_id)

        while self._running:
            if max_jobs and jobs_processed >= max_jobs:
                logger.info(
                    "Worker %s reached max jobs limit: %d", self.worker_id, max_jobs
                )
                break

            # Try to get a job from the queue
            job_data = await self._redis.brpop(self.queue_name, timeout=5)

            if not job_data:
                # No jobs available, update heartbeat and continue
                await self._update_heartbeat()
                continue

            # Parse job
            job = CrawlJob.from_dict(json.loads(job_data[1]))

            # Process job
            await self._process_job(job)
            jobs_processed += 1

        logger.info(
            "Worker %s stopped. Processed %d jobs", self.worker_id, jobs_processed
        )

    async def stop(self) -> None:
        """Stop the worker."""
        self._running = False
        logger.info("Worker %s stopping...", self.worker_id)

    async def _process_job(self, job: CrawlJob) -> None:
        """Process a single job."""
        logger.info(
            "Worker %s processing job %s: %s/%s",
            self.worker_id,
            job.job_id,
            job.platform,
            job.keyword,
        )

        # Update job status
        job.status = JobStatus.PROCESSING
        job.started_at = time.time()
        job.worker_id = self.worker_id
        await self._save_job(job)

        # Update worker stats
        self._stats.current_job = job.job_id
        self._stats.platform = job.platform
        await self._update_stats()

        try:
            # Get handler for platform
            handler = self._handlers.get(job.platform)
            if not handler:
                raise ValueError(f"No handler registered for platform: {job.platform}")

            # Execute handler
            results = await handler(job.keyword, {})

            # Store results
            for result in results:
                result["_job_id"] = job.job_id
                result["_worker_id"] = self.worker_id
                await self._redis.lpush(self.result_queue, json.dumps(result))

            # Update job status
            job.status = JobStatus.COMPLETED
            job.completed_at = time.time()
            job.result_count = len(results)

            # Update stats
            self._stats.jobs_completed += 1
            self._stats.current_job = None

            logger.info(
                "Worker %s completed job %s: %d results",
                self.worker_id,
                job.job_id,
                len(results),
            )

        except Exception as e:
            # Handle failure
            job.error = str(e)
            job.retry_count += 1

            if job.retry_count < job.max_retries:
                # Requeue for retry
                job.status = JobStatus.PENDING
                job_data = json.dumps(job.to_dict())
                await self._redis.lpush(self.queue_name, job_data)
                logger.warning(
                    "Worker %s failed job %s, retrying (%d/%d): %s",
                    self.worker_id,
                    job.job_id,
                    job.retry_count,
                    job.max_retries,
                    e,
                )
            else:
                job.status = JobStatus.FAILED
                job.completed_at = time.time()
                self._stats.jobs_failed += 1
                self._stats.current_job = None
                logger.error(
                    "Worker %s failed job %s permanently: %s",
                    self.worker_id,
                    job.job_id,
                    e,
                )

        await self._save_job(job)
        await self._update_stats()

    async def _save_job(self, job: CrawlJob) -> None:
        """Save job status to Redis."""
        await self._redis.hset(
            f"{self.stats_key}:jobs", job.job_id, json.dumps(job.to_dict())
        )

    async def _update_stats(self) -> None:
        """Update worker statistics in Redis."""
        self._stats.last_heartbeat = time.time()
        await self._redis.hset(
            f"{self.stats_key}:workers",
            self.worker_id,
            json.dumps(self._stats.to_dict()),
        )

    async def _update_heartbeat(self) -> None:
        """Update worker heartbeat."""
        self._stats.last_heartbeat = time.time()
        await self._redis.hset(
            f"{self.stats_key}:workers",
            self.worker_id,
            json.dumps(self._stats.to_dict()),
        )


async def run_distributed_crawl(
    keywords: List[str],
    platform: str,
    *,
    redis_url: str = "redis://localhost:6379",
    num_workers: int = 4,
    config: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Run a distributed crawl job.

    This is a convenience function that sets up master and workers,
    distributes jobs, and collects results.

    Args:
        keywords: List of keywords to crawl
        platform: Platform name
        redis_url: Redis connection URL
        num_workers: Number of worker processes
        config: Optional crawler configuration

    Returns:
        List of crawl results
    """
    from pachong import PachongCrawler

    # Create master
    master = DistributedCrawler(redis_url=redis_url)

    # Create workers
    workers = []
    for i in range(num_workers):
        worker = Worker(redis_url=redis_url)

        # Register handler that uses PachongCrawler
        async def handler(keyword: str, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
            crawler = PachongCrawler(cfg or config or {})
            method = getattr(crawler, f"crawl_{platform}")
            results = await crawler.run_async(method, [keyword])
            await crawler.close()
            return results

        worker.register_handler(platform, handler)
        workers.append(worker)

    # Distribute jobs
    job_ids = await master.distribute_jobs(keywords, platform, config=config)

    # Start workers in background
    worker_tasks = [
        asyncio.create_task(w.start(max_jobs=len(keywords))) for w in workers
    ]

    # Wait for completion
    results = await master.wait_for_completion(
        on_progress=lambda p: logger.info(
            "Progress: %.1f%% (%d/%d)", p["progress"] * 100, p["completed"], p["total"]
        )
    )

    # Stop workers
    for w in workers:
        await w.stop()

    # Wait for workers to finish
    await asyncio.gather(*worker_tasks, return_exceptions=True)

    # Close connections
    await master.close()
    for w in workers:
        await w.close()

    return results
