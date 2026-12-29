import asyncio
import re
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from astrbot.api import logger
from astrbot.api.all import MessageChain
from astrbot.core.message.components import Image, Plain
from astrbot.core.platform.astr_message_event import AstrMessageEvent

from .config import PluginConfig
from .stats import event_stats_session
from .stats_commands import stats_report


def parse_hour(value: str | int) -> int:
    if not re.fullmatch(r"[0-9]{1,2}", str(value)):
        raise ValueError("时间须为 0–24 的整点小时")
    hour = int(value)
    if hour > 24:
        raise ValueError("时间须为 0–24 的整点小时")
    return hour % 24


class StatsSchedule:
    def __init__(self, config: PluginConfig):
        self.cfg = config
        self.scheduler = AsyncIOScheduler(timezone=config.timezone)

    def _short_target_platform(self) -> str | None:
        # AstrBot loads plugins before starting platform adapters.
        platforms = [
            platform["id"]
            for platform in self.cfg.context.get_config().get("platform", [])
            if platform.get("enable") and platform.get("id")
        ]
        if "default" in platforms:
            return "default"
        return platforms[0] if len(platforms) == 1 else None

    def _resolve_session(self, target: str) -> str:
        target = target.strip()
        if re.fullmatch(r"[gu]?[0-9]+", target):
            platform = self._short_target_platform()
            if platform is None:
                raise ValueError("未找到默认机器人，请填写完整会话 ID")
            message_type = "FriendMessage" if target.startswith("u") else "GroupMessage"
            target = f"{platform}:{message_type}:{target.lstrip('gu')}"
        platform, _, remainder = target.partition(":")
        message_type, _, session_id = remainder.partition(":")
        if not platform or message_type not in ("GroupMessage", "FriendMessage") or not session_id:
            raise ValueError("请填写群聊或私聊的完整会话 ID")
        return target

    def _parse_target(self, entry: str | int) -> tuple[str, int]:
        entry = str(entry).strip()
        target, separator, hour = entry.rpartition("@")
        if not separator:
            target, hour = entry, self.cfg.stats_schedule_hour
        return self._resolve_session(target), parse_hour(hour)

    def _target_entry(self, session: str, hour: int) -> str:
        platform, message_type, session_id = session.split(":", 2)
        if platform == self._short_target_platform() and re.fullmatch(r"[0-9]+", session_id):
            prefix = "g" if message_type == "GroupMessage" else "u"
            session = f"{prefix}{session_id}"
        return f"{session}@{hour}"

    def _targets_without(self, session: str) -> list[str]:
        targets = []
        for entry in self.cfg.stats_schedule_targets:
            target = str(entry).rsplit("@", 1)[0]
            try:
                if self._resolve_session(target) == session:
                    continue
            except ValueError:
                pass
            targets.append(entry)
        return targets

    def _save_targets(self, targets: list[str], *, enable: bool = False) -> bool:
        old_targets = self.cfg.stats_schedule_targets
        old_enabled = self.cfg.stats_schedule_enabled
        old_stats_enabled = self.cfg.stats_enabled
        self.cfg.stats_schedule_targets = targets
        if enable:
            self.cfg.stats_schedule_enabled = True
            self.cfg.stats_enabled = True
        try:
            self.cfg.save_config()
        except Exception:
            self.cfg.stats_schedule_targets = old_targets
            self.cfg.stats_schedule_enabled = old_enabled
            self.cfg.stats_enabled = old_stats_enabled
            logger.exception("[stats] 保存定时统计配置失败")
            return False
        return True

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
        self.refresh()

    def refresh(self) -> None:
        if not self.cfg.stats_schedule_enabled:
            self.scheduler.remove_all_jobs()
            return
        targets: dict[str, int] = {}
        for entry in self.cfg.stats_schedule_targets:
            try:
                session, hour = self._parse_target(entry)
                targets[session] = hour
            except ValueError as exc:
                logger.warning("[stats] 定时发送目标配置无效：%s", exc)
        for job in self.scheduler.get_jobs():
            if job.id not in targets:
                self.scheduler.remove_job(job.id)
        for session, hour in targets.items():
            trigger = CronTrigger(hour=hour, minute=0, second=0, timezone=self.cfg.timezone)
            existing = self.scheduler.get_job(session)
            if existing is not None and str(existing.trigger) == str(trigger):
                continue
            self.scheduler.add_job(
                self._deliver,
                trigger=trigger,
                id=session,
                args=[session],
                max_instances=1,
                replace_existing=True,
            )

    async def _deliver(self, session: str) -> None:
        if (
            not self.cfg.stats.enabled
            or not self.cfg.stats_schedule_enabled
            or self.scheduler.get_job(session) is None
        ):
            return
        try:
            days = min(7, max(1, self.cfg.stats_max_days))
            report = await stats_report(self.cfg, days, session)
            if (
                not self.cfg.stats.enabled
                or not self.cfg.stats_schedule_enabled
                or self.scheduler.get_job(session) is None
            ):
                return
            component = Image.fromFileSystem(str(report)) if isinstance(report, Path) else Plain(report)
            if not await self.cfg.context.send_message(session, MessageChain([component])):
                logger.warning("[stats] 定时统计发送失败，未找到对应机器人")
        except Exception:
            logger.exception("[stats] 定时统计发送失败")

    async def enable_for_event(
        self, event: AstrMessageEvent, raw_hour: str, lock: asyncio.Lock
    ) -> str:
        if not event.is_admin():
            return "仅管理员可开启定时解析统计。"
        if not (event.is_private_chat() or event.get_group_id()):
            return "请在私聊或群聊中开启解析统计。"
        try:
            hour = parse_hour(raw_hour or "21")
        except ValueError:
            return "请输入正确的 24 小时制整点时间（0–24，例如 19；24 表示次日 0 点）。"

        session = event_stats_session(event)
        async with lock:
            targets = self._targets_without(session)
            targets.append(self._target_entry(session, int(raw_hour or "21")))
            if not self._save_targets(targets, enable=True):
                return "定时解析统计配置保存失败，请稍后重试。"
            self.cfg.stats.enabled = True
            await self.cfg.stats.initialize()
            self.refresh()

        target_name = "本私聊" if event.is_private_chat() else "本群"
        return f"将在每日 {hour:02d} 点发送{target_name}的解析统计。"

    async def disable_for_event(self, event: AstrMessageEvent, lock: asyncio.Lock) -> str:
        if not event.is_admin():
            return "仅管理员可关闭定时解析统计。"
        if not (event.is_private_chat() or event.get_group_id()):
            return "请在私聊或群聊中关闭定时解析统计。"
        session = event_stats_session(event)
        target_name = "本私聊" if event.is_private_chat() else "本群"
        async with lock:
            targets = self._targets_without(session)
            if len(targets) == len(self.cfg.stats_schedule_targets):
                return f"{target_name}未设置定时解析统计。"
            if not self._save_targets(targets):
                return "定时解析统计配置保存失败，请稍后重试。"
            self.refresh()
        return f"已关闭{target_name}的定时解析统计。"

    async def stop(self) -> None:
        if self.scheduler.running:
            self.scheduler.remove_all_jobs()
            self.scheduler.shutdown(wait=False)
