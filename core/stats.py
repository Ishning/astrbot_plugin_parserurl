from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager, closing, suppress
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from zoneinfo import ZoneInfo

from astrbot.api import logger

if TYPE_CHECKING:
    from astrbot.core.platform.astr_message_event import AstrMessageEvent

SendMetric = Literal["send", "subscription_send"]
Metric = Literal["parse", "download", "send", "subscription", "subscription_send"]
Outcome = Literal["success", "failure", "skipped"]


@dataclass
class Count:
    success: int = 0
    failure: int = 0
    skipped: int = 0

    @property
    def total(self) -> int:
        return self.success + self.failure

    def rate(self, count: int) -> str:
        return f"{count / self.total:.1%}" if self.total else "—"

    def failures(self) -> str:
        return f"{self.failure:,} / {self.total:,}" if self.total else "—"

    def add(self, outcome: Outcome, count: int) -> None:
        setattr(self, outcome, getattr(self, outcome) + count)


@dataclass
class StatsSnapshot:
    dates: dict[date, Count]
    hours: list[Count]
    totals: dict[Metric, Count]
    platforms: dict[str, dict[Metric, Count]]
    sessions: dict[str, Count] | None
    subscription_hours: list[dict[str, int]] = field(default_factory=lambda: [{} for _ in range(24)])
    subscription_dates: dict[date, dict[str, int]] = field(default_factory=dict)

    def subscriptions(self) -> dict[str, Count]:
        return dict(sorted(
            (
                (platform, metrics["subscription"])
                for platform, metrics in self.platforms.items()
                if metrics["subscription"].total
            ),
            key=lambda item: (-item[1].total, item[0]),
        ))

    @property
    def peak(self) -> tuple[date, Count] | None:
        if not self.totals["parse"].total:
            return None
        return max(self.dates.items(), key=lambda item: item[1].total)


def metric_counts() -> dict[Metric, Count]:
    return {
        metric: Count()
        for metric in ("parse", "download", "send", "subscription", "subscription_send")
    }


def subscription_sessions(
    platforms: list[str] | None, groups: Iterable[str], users: Iterable[str]
) -> set[str]:
    """Build the same session identifiers used by proactive sends."""
    targets = {
        *(f"GroupMessage:{group}" for group in groups if group),
        *(f"FriendMessage:{user}" for user in users if user),
    }
    return {
        f"{platform}:{target}"
        for value in platforms or ["default"]
        if (platform := str(value).strip())
        for target in targets
    }


def event_stats_session(event: AstrMessageEvent) -> str:
    session = event.unified_msg_origin
    platform, _, remainder = session.partition(":")
    message_type, _, _ = remainder.partition(":")
    if message_type == "GroupMessage" and (group := event.get_group_id()):
        return f"{platform}:{message_type}:{group}"
    return session


class Stats:
    def __init__(
        self, path: Path, timezone: ZoneInfo, *, enabled: bool, retention_days: int
    ) -> None:
        self.path = path
        self.timezone = timezone
        self.enabled = enabled
        self.retention_days = min(365, max(0, retention_days))
        self._lock = asyncio.Lock()
        self._maintained_on: date | None = None
        self._retention_task: asyncio.Task[None] | None = None

    async def initialize(self) -> None:
        if self.enabled or self.path.is_file():
            await self._maintain_safely()
            if self.retention_days and self._retention_task is None:
                self._retention_task = asyncio.create_task(self._run_retention())

    async def close(self) -> None:
        if self._retention_task is not None:
            self._retention_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._retention_task
            self._retention_task = None

    async def _run_retention(self) -> None:
        while True:
            await asyncio.sleep(3600)
            await self._maintain_safely()

    async def _maintain_safely(self) -> None:
        try:
            async with self._lock:
                await self._maintain(datetime.now(self.timezone).date())
        except (OSError, sqlite3.Error) as exc:
            logger.warning("[stats] 数据库维护失败 (%s)", type(exc).__name__)

    async def _maintain(self, today: date) -> None:
        if self._maintained_on != today:
            await asyncio.to_thread(self._prepare, today)
            self._maintained_on = today

    def _prepare(self, today: date) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS counts (
                    day TEXT NOT NULL,
                    hour INTEGER NOT NULL,
                    session TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    PRIMARY KEY (day, hour, session, platform, metric, outcome)
                )
            """)
            if self.retention_days:
                cutoff = today - timedelta(days=self.retention_days - 1)
                db.execute("DELETE FROM counts WHERE day < ?", (cutoff.isoformat(),))

    async def record(
        self, metric: Metric, outcome: Outcome, platform: str, session: str = "",
        *, subscription_targets: Iterable[str] = (),
    ) -> None:
        if not self.enabled:
            return
        try:
            async with self._lock:
                now = datetime.now(self.timezone)
                await self._maintain(now.date())
                await asyncio.to_thread(
                    self._increment, now, session, platform, metric, outcome,
                    tuple(target for target in dict.fromkeys(subscription_targets) if target),
                )
        except (OSError, sqlite3.Error) as exc:
            logger.warning("[stats] %s 计数写入失败 (%s)", metric, type(exc).__name__)

    def _increment(
        self, now: datetime, session: str, platform: str, metric: Metric, outcome: Outcome,
        subscription_targets: tuple[str, ...] = (),
    ) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                """
                INSERT INTO counts VALUES (?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(day, hour, session, platform, metric, outcome)
                DO UPDATE SET count = count + 1
                """,
                (
                    (now.date().isoformat(), now.hour, target, platform, metric, outcome)
                    for target in (session, *subscription_targets)
                ),
            )

    async def snapshot(self, days: int, session: str | None) -> StatsSnapshot:
        if not 1 <= days <= 365:
            raise ValueError("days must be in 1..365")
        async with self._lock:
            today = datetime.now(self.timezone).date()
            await self._maintain(today)
            return await asyncio.to_thread(self._snapshot, today, days, session)

    def _snapshot(self, today: date, days: int, session: str | None) -> StatsSnapshot:
        since = today - timedelta(days=days - 1)
        snapshot = StatsSnapshot(
            {since + timedelta(days=offset): Count() for offset in range(days)},
            [Count() for _ in range(24)],
            metric_counts(),
            {},
            {} if session is None else None,
        )
        query = """
            SELECT day, hour, session, platform, metric, outcome, count
            FROM counts WHERE day BETWEEN ? AND ?
        """
        today_key = today.isoformat()
        params = (since.isoformat(), today_key)
        if session is not None:
            query += " AND session = ?"
            params += (session,)
        else:
            query += " AND (metric != 'subscription' OR session = '')"
        with closing(sqlite3.connect(self.path)) as db:
            for day, hour, target, platform, metric, outcome, count in db.execute(query, params):
                snapshot.totals[metric].add(outcome, count)
                if platform not in snapshot.platforms:
                    snapshot.platforms[platform] = metric_counts()
                snapshot.platforms[platform][metric].add(outcome, count)
                if metric == "subscription_send":
                    # Older databases recorded all sends under "send".
                    snapshot.totals["send"].add(outcome, count)
                    snapshot.platforms[platform]["send"].add(outcome, count)
                if metric == "subscription":
                    daily = snapshot.subscription_dates.setdefault(date.fromisoformat(day), {})
                    daily[platform] = daily.get(platform, 0) + count
                    if day == today_key:
                        hourly = snapshot.subscription_hours[hour]
                        hourly[platform] = hourly.get(platform, 0) + count
                if metric == "parse":
                    snapshot.dates[date.fromisoformat(day)].add(outcome, count)
                    snapshot.hours[hour].add(outcome, count)
                    if snapshot.sessions is not None and target:
                        snapshot.sessions.setdefault(target, Count()).add(outcome, count)
        return snapshot


@asynccontextmanager
async def track_outcome(
    stats: Stats | None,
    metric: Metric,
    platform: str,
    session: str = "",
    *,
    skipped: tuple[type[Exception], ...] = (),
    subscription_targets: Iterable[str] = (),
) -> AsyncIterator[Callable[[Outcome], None]]:
    outcome: Outcome = "success"

    def set_outcome(value: Outcome) -> None:
        nonlocal outcome
        outcome = value

    async def record(value: Outcome) -> None:
        if stats is not None:
            if subscription_targets:
                await stats.record(
                    metric, value, platform, session, subscription_targets=subscription_targets
                )
            else:
                await stats.record(metric, value, platform, session)

    try:
        yield set_outcome
    except Exception as exc:
        await record("skipped" if isinstance(exc, skipped) else "failure")
        raise
    else:
        await record(outcome)
