import asyncio
import sqlite3
from pathlib import Path
from uuid import uuid4

from astrbot.api import logger
from astrbot.core.message.components import Image, Plain
from astrbot.core.platform.astr_message_event import AstrMessageEvent

from .config import PluginConfig
from .parsers.base import BaseParser
from .render import Renderer
from .stats import event_stats_session
from .stats_render import render_stats

UNMASKED_TARGETS_NOTICE = "会话标识的私人/群聊号码脱敏未开启请注意号码安全。"


async def stats_reply(
    config: PluginConfig,
    event: AstrMessageEvent,
    raw_days: str,
    *,
    global_scope: bool,
):
    if not event.is_admin():
        return event.plain_result("仅管理员可查询解析统计。")
    if not (event.is_private_chat() or event.get_group_id()):
        return event.plain_result("请在私聊或群聊中查询解析统计。")
    if not config.stats.enabled and not config.stats.path.is_file():
        return event.plain_result("解析统计尚未启用，可在插件后台开启。")

    limit = min(365, max(1, config.stats_max_days))
    try:
        days = int(raw_days) if raw_days else min(7, limit)
    except ValueError:
        days = 0
    if not 1 <= days <= limit:
        return event.plain_result(f"请填写 1–{limit} 之间的统计天数。")

    report = await stats_report(config, days, None if global_scope else event_stats_session(event))
    if global_scope and not config.stats_mask_targets:
        if isinstance(report, Path):
            return event.chain_result([
                Plain(UNMASKED_TARGETS_NOTICE),
                Image.fromFileSystem(str(report)),
            ])
        return event.plain_result(f"{report}\n{UNMASKED_TARGETS_NOTICE}")
    if isinstance(report, Path):
        return event.image_result(str(report))
    return event.plain_result(report)


async def stats_report(config: PluginConfig, days: int, session: str | None) -> Path | str:
    """Generate the same report for manual queries and scheduled deliveries."""
    try:
        snapshot = await config.stats.snapshot(days, session)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("[stats] 查询失败 (%s)", type(exc).__name__)
        return "暂时无法读取解析统计。"

    path = config.cache_dir / f"stats_{uuid4().hex}.png"
    platform_names = {
        parser.platform.name: parser.platform.display_name
        for parser in BaseParser.get_all_subclass()
    }
    try:
        await asyncio.to_thread(
            render_stats,
            snapshot,
            platform_names,
            path,
            Renderer.DEFAULT_FONT_PATH,
            top_targets=min(20, max(1, config.stats_top_targets)),
            mask_targets=config.stats_mask_targets,
        )
    except Exception as exc:
        logger.warning("[stats] 出图失败 (%s)", type(exc).__name__)
        parses = snapshot.totals["parse"]
        downloads = snapshot.totals["download"]
        sends = snapshot.totals["send"]
        fetched = snapshot.totals["subscription"]
        pushed = snapshot.totals["subscription_send"]
        summary = (
            f"近 {days} 天解析统计\n"
            f"解析 {parses.total} 次，成功率 {parses.rate(parses.success)}\n"
            f"下载失败 {downloads.failures()}，失败率 {downloads.rate(downloads.failure)}\n"
            f"发送失败 {sends.failures()}，失败率 {sends.rate(sends.failure)}\n"
            f"订阅获取 {fetched.total} 次，日均 {fetched.total / days:.1f} 次\n"
            f"订阅发送成功率 {pushed.rate(pushed.success)}，失败 {pushed.failures()}"
        )
        subscriptions = snapshot.subscriptions()
        for platform, count in subscriptions.items():
            name = platform_names.get(platform, platform)
            summary += f"\n{name} 获取 {count.total} 次，成功 {count.success} 次，失败 {count.failure} 次"
        if not subscriptions:
            summary += "\n暂无订阅获取记录"
        return summary
    return path
