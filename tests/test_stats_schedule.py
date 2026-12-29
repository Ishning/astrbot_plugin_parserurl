import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from astrbot.core.message.components import Image

from core import stats_schedule
from core.stats_schedule import StatsSchedule, parse_hour


def make_config():
    return SimpleNamespace(
        timezone=ZoneInfo("Asia/Shanghai"),
        stats=SimpleNamespace(enabled=True, initialize=AsyncMock()),
        stats_enabled=True,
        stats_schedule_enabled=False,
        stats_schedule_targets=["123", "u456@20"],
        stats_schedule_hour=18,
        stats_max_days=365,
        context=SimpleNamespace(
            get_config=Mock(return_value={"platform": [{"id": "qq", "enable": True}]}),
            send_message=AsyncMock(return_value=True),
        ),
        save_config=Mock(),
    )


def make_event(session="qq:GroupMessage:123", *, private=False, admin=True):
    return SimpleNamespace(
        is_admin=lambda: admin,
        is_private_chat=lambda: private,
        get_group_id=lambda: "" if private else "123",
        unified_msg_origin=session,
    )


@pytest.mark.parametrize(("value", "expected"), [("19", 19), ("24", 0), ("0", 0), ("07", 7)])
def test_hour_format(value, expected):
    assert parse_hour(value) == expected


@pytest.mark.parametrize("value", ("25", "-1", "19:30", "19.5"))
def test_invalid_hour_format(value):
    with pytest.raises(ValueError):
        parse_hour(value)


@pytest.mark.asyncio
async def test_enable_replaces_current_target_preserves_other_schedule_and_defaults():
    config = make_config()
    schedule = StatsSchedule(config)
    lock = asyncio.Lock()
    schedule.start()
    try:
        assert not schedule.scheduler.get_jobs()
        assert "管理员" in await schedule.enable_for_event(make_event(admin=False), "19", lock)
        assert "正确" in await schedule.enable_for_event(make_event(), "25", lock)
        config.save_config.assert_not_called()

        assert "19 点发送本群" in await schedule.enable_for_event(make_event(), "19", lock)
        assert config.stats_schedule_enabled is True
        assert config.stats_schedule_targets == ["u456@20", "g123@19"]
        assert schedule.scheduler.get_job("qq:GroupMessage:123").next_run_time.hour == 19
        assert schedule.scheduler.get_job("qq:FriendMessage:456").next_run_time.hour == 20

        event = make_event("qq:FriendMessage:789", private=True)
        assert "21 点发送本私聊" in await schedule.enable_for_event(event, "", lock)
        assert config.stats_schedule_targets[-1] == "u789@21"
        assert schedule.scheduler.get_job("qq:FriendMessage:789").next_run_time.hour == 21

        config.save_config.side_effect = OSError
        assert "保存失败" in await schedule.enable_for_event(event, "9", lock)
        assert config.stats_schedule_targets[-1] == "u789@21"
        assert schedule.scheduler.get_job("qq:FriendMessage:789").next_run_time.hour == 21
    finally:
        await schedule.stop()


@pytest.mark.asyncio
async def test_delivery_uses_only_target_session(monkeypatch):
    config = make_config()
    schedule = StatsSchedule(config)
    render = AsyncMock(return_value=Path("/tmp/sample.png"))
    monkeypatch.setattr(stats_schedule, "stats_report", render)
    session = "qq:GroupMessage:123"
    await schedule._deliver(session)
    config.context.send_message.assert_not_awaited()

    config.stats_schedule_enabled = True
    schedule.start()
    try:
        await schedule._deliver(session)
        render.assert_awaited_once_with(config, 7, session)
        target, message = config.context.send_message.await_args.args
        assert target == session
        assert isinstance(message.chain[0], Image)
    finally:
        await schedule.stop()


@pytest.mark.asyncio
async def test_disable_removes_only_current_session_and_its_aliases():
    config = make_config()
    config.stats_schedule_enabled = True
    config.stats_schedule_targets = ["g123@19", "qq:GroupMessage:123@18", "u456@24"]
    schedule = StatsSchedule(config)
    lock = asyncio.Lock()
    schedule.start()
    try:
        assert schedule.scheduler.get_job("qq:FriendMessage:456").next_run_time.hour == 0
        assert "管理员" in await schedule.disable_for_event(make_event(admin=False), lock)
        config.save_config.assert_not_called()
        assert "已关闭本群" in await schedule.disable_for_event(make_event(), lock)
        assert config.stats_schedule_targets == ["u456@24"]
        assert config.stats.enabled and config.stats_schedule_enabled
        assert schedule.scheduler.get_job("qq:GroupMessage:123") is None
        assert schedule.scheduler.get_job("qq:FriendMessage:456") is not None
        assert "未设置" in await schedule.disable_for_event(make_event(), lock)
        config.save_config.assert_called_once()
    finally:
        await schedule.stop()


def test_short_targets_route_to_default_when_multiple_bots_exist():
    config = make_config()
    config.context.get_config.return_value["platform"].append({"id": "default", "enable": True})
    schedule = StatsSchedule(config)
    assert schedule._parse_target("g123@19") == ("default:GroupMessage:123", 19)
    assert schedule._parse_target(123) == ("default:GroupMessage:123", 18)
    assert schedule._parse_target("u456@24") == ("default:FriendMessage:456", 0)
    assert schedule._target_entry("qq:GroupMessage:123", 19) == "qq:GroupMessage:123@19"


@pytest.mark.asyncio
async def test_saved_targets_are_restored_before_adapters_start():
    config = make_config()
    config.stats_schedule_enabled = True
    config.stats_schedule_targets = ["g123@19", "u456@24"]
    config.context.get_config.return_value["platform"].append({"id": "disabled", "enable": False})
    config.context.platform_manager = SimpleNamespace(platform_insts=[])
    schedule = StatsSchedule(config)
    schedule.start()
    try:
        assert schedule.scheduler.get_job("qq:GroupMessage:123").next_run_time.hour == 19
        assert schedule.scheduler.get_job("qq:FriendMessage:456").next_run_time.hour == 0
    finally:
        await schedule.stop()


@pytest.mark.asyncio
async def test_disabling_private_schedule_during_render_prevents_send(monkeypatch):
    config = make_config()
    config.stats_schedule_enabled = True
    schedule = StatsSchedule(config)
    lock = asyncio.Lock()
    session = "qq:FriendMessage:456"

    async def report(*args):
        event = make_event(session, private=True)
        assert "已关闭本私聊" in await schedule.disable_for_event(event, lock)
        return Path("/tmp/sample.png")

    monkeypatch.setattr(stats_schedule, "stats_report", report)
    schedule.start()
    try:
        await schedule._deliver(session)
        assert config.stats_schedule_targets == ["123"]
        config.context.send_message.assert_not_awaited()
    finally:
        await schedule.stop()
