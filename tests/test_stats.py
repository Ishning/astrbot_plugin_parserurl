import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from core.exception import (
    DownloadConnectionRefusedException,
    DownloadException,
    DurationLimitException,
    SizeLimitException,
)
from core.stats import Stats, subscription_sessions, track_outcome
from core.stats_commands import UNMASKED_TARGETS_NOTICE, stats_reply
from core.stats_render import render_stats


@pytest.mark.asyncio
async def test_stats_isolate_sessions_and_preserve_outcomes(tmp_path):
    path = tmp_path / "stats" / "stats.sqlite3"
    timezone = ZoneInfo("Asia/Shanghai")
    stats = Stats(path, timezone, enabled=True, retention_days=0)
    await asyncio.gather(
        *(stats.record("parse", "success", "bilibili", "chat-a") for _ in range(15))
    )
    with pytest.raises(RuntimeError):
        async with track_outcome(stats, "parse", "bilibili", "chat-b"):
            raise RuntimeError
    with pytest.raises(asyncio.CancelledError):
        async with track_outcome(stats, "parse", "bilibili", "chat-a"):
            raise asyncio.CancelledError
    with pytest.raises(ValueError):
        async with track_outcome(stats, "download", "bilibili", "chat-a", skipped=(ValueError,)):
            raise ValueError
    async with track_outcome(stats, "send", "bilibili", "chat-b") as outcome:
        outcome("failure")
    await stats.record("download", "failure", "bilibili", "chat-a")
    await stats.record("subscription", "success", "bilibili")
    await stats.close()

    reopened = Stats(path, timezone, enabled=True, retention_days=0)
    global_stats = await reopened.snapshot(7, None)
    assert global_stats.totals["parse"].total == 16
    assert global_stats.totals["parse"].failure == 1
    assert global_stats.totals["download"].failures() == "1 / 1"
    assert global_stats.totals["download"].skipped == 1
    assert global_stats.totals["send"].failure == 1
    assert global_stats.totals["subscription"].success == 1
    assert len(global_stats.hours) == 24
    assert sum(hour.total for hour in global_stats.hours) == 16
    assert global_stats.sessions["chat-a"].total == 15
    local = await reopened.snapshot(7, "chat-a")
    assert local.sessions is None
    assert local.peak[1].total == 15
    assert local.totals["send"].total == 0
    assert local.totals["subscription"].total == 0


@pytest.mark.asyncio
async def test_retention_and_rendering(tmp_path):
    path = tmp_path / "stats" / "stats.sqlite3"
    timezone = ZoneInfo("Asia/Shanghai")
    stats = Stats(path, timezone, enabled=True, retention_days=0)
    await stats.record("parse", "success", "pixiv", "chat-a")
    yesterday = datetime.now(timezone) - timedelta(days=1)
    await asyncio.to_thread(stats._increment, yesterday, "chat-b", "pixiv", "parse", "failure")
    assert (await stats.snapshot(2, None)).totals["parse"].total == 2

    limited = Stats(path, timezone, enabled=True, retention_days=1)
    await limited.initialize()
    try:
        font = Path(__file__).parents[1] / "core/resources/HYSongYunLangHeiW-1.ttf"
        for days, session, total in ((365, None, 1), (7, "chat-a", 1), (7, "chat-b", 0)):
            snapshot = await limited.snapshot(days, session)
            assert snapshot.totals["parse"].total == total
            output = tmp_path / "cache" / f"{days}-{session}.png"
            render_stats(snapshot, {"pixiv": "Pixiv"}, output, font, top_targets=10, mask_targets=True)
            with Image.open(output) as image:
                assert image.format == "PNG"
                assert image.width == 960
                assert image.height > 1000
    finally:
        await limited.close()


@pytest.mark.asyncio
async def test_stats_command_validates_scope_and_renders(tmp_path):
    stats = Stats(tmp_path / "stats.sqlite3", ZoneInfo("UTC"), enabled=True, retention_days=0)
    config = SimpleNamespace(
        stats=stats, stats_max_days=7, stats_top_targets=10,
        stats_mask_targets=True, cache_dir=tmp_path / "cache",
    )
    event = SimpleNamespace(
        is_private_chat=Mock(return_value=False), is_admin=Mock(return_value=True),
        get_group_id=lambda: "20", plain_result=lambda text: text, image_result=Path,
        chain_result=lambda chain: chain,
        unified_msg_origin="test:GroupMessage:isolated_20",
    )
    await stats.record("parse", "success", "bilibili", "test:GroupMessage:20")
    await stats.record("subscription", "success", "pixiv", subscription_targets=("test:GroupMessage:20",))
    stats.snapshot = AsyncMock(wraps=stats.snapshot)
    event.is_admin.return_value = False
    assert "管理员" in await stats_reply(config, event, "", global_scope=False)
    assert "管理员" in await stats_reply(config, event, "", global_scope=True)
    stats.snapshot.assert_not_awaited()
    event.is_admin.return_value = True
    assert (await stats_reply(config, event, "7", global_scope=False)).is_file()
    stats.snapshot.assert_awaited_once_with(7, "test:GroupMessage:20")
    assert (await stats_reply(config, event, "7", global_scope=True)).is_file()
    stats.snapshot.assert_awaited_with(7, None)
    config.stats_mask_targets = False
    result = await stats_reply(config, event, "7", global_scope=True)
    assert result[0].text == UNMASKED_TARGETS_NOTICE
    assert (await stats_reply(config, event, "7", global_scope=False)).is_file()
    event.is_private_chat.return_value = True
    event.is_admin.return_value = False
    assert "管理员" in await stats_reply(config, event, "", global_scope=True)
    event.is_admin.return_value = True
    result = await stats_reply(config, event, "7", global_scope=True)
    assert result[0].text == UNMASKED_TARGETS_NOTICE
    assert "1–7" in await stats_reply(config, event, "8", global_scope=False)
    assert (await stats_reply(config, event, "7", global_scope=False)).is_file()


@pytest.mark.asyncio
async def test_shared_subscription_does_not_duplicate_global_count(tmp_path):
    stats = Stats(tmp_path / "stats.sqlite3", ZoneInfo("UTC"), enabled=True, retention_days=0)
    private = "test:FriendMessage:10"
    group = "test:GroupMessage:20"
    shared = subscription_sessions(["test", " test "], ["20", "20"], ["10"])
    group_only = subscription_sessions(["test"], ["20"], [])
    assert shared == {private, group}

    # Existing aggregate history has no target attribution.
    await stats.record("subscription", "success", "pixiv")
    for targets in (shared, group_only):
        async with track_outcome(stats, "subscription", "bilibili", subscription_targets=targets):
            pass
        for session in targets:
            await stats.record("subscription_send", "success", "bilibili", session)

    for session, checks, sends in ((private, 1, 1), (group, 2, 2), (None, 2, 3)):
        snapshot = await stats.snapshot(1, session)
        assert snapshot.subscriptions()["bilibili"].success == checks
        assert snapshot.totals["send"].success == sends
        assert snapshot.totals["subscription_send"].success == sends
        assert sum(sum(hour.values()) for hour in snapshot.subscription_hours) == checks + (session is None)
        assert ("pixiv" in snapshot.subscriptions()) == (session is None)

    with pytest.raises(RuntimeError):
        async with track_outcome(stats, "subscription", "bilibili", subscription_targets=group_only):
            raise RuntimeError
    assert (await stats.snapshot(1, group)).subscriptions()["bilibili"].failure == 1
    assert (await stats.snapshot(1, private)).subscriptions()["bilibili"].failure == 0
    assert (await stats.snapshot(1, "test:GroupMessage:30")).subscriptions() == {}


@pytest.mark.asyncio
async def test_sender_counts_false_result_and_preserves_exception(tmp_path):
    from core.sender import MessageSender

    stats = Stats(tmp_path / "stats.sqlite3", ZoneInfo("UTC"), enabled=True, retention_days=0)
    sender = MessageSender(SimpleNamespace(stats=stats), None)
    await sender._send("send", AsyncMock(return_value=None), "bilibili", "chat-a", "preview")
    await sender._send("subscription_send", AsyncMock(return_value=False), "bilibili", "chat-a", "media")
    with pytest.raises(RuntimeError):
        await sender._send("subscription_send", AsyncMock(side_effect=RuntimeError), "bilibili", "chat-a", "media")
    snapshot = await stats.snapshot(1, "chat-a")
    assert snapshot.totals["send"].failures() == "2 / 3"
    assert snapshot.totals["subscription_send"].failures() == "2 / 2"
    assert snapshot.platforms["bilibili"]["send"].failures() == "2 / 3"


@pytest.mark.asyncio
async def test_subscription_distribution_only_counts_today(tmp_path):
    timezone = ZoneInfo("Asia/Shanghai")
    stats = Stats(tmp_path / "stats.sqlite3", timezone, enabled=True, retention_days=0)
    await stats.initialize()
    today = datetime.now(timezone).replace(hour=8)
    yesterday = today - timedelta(days=1)
    private = "test:FriendMessage:10"
    await asyncio.to_thread(
        stats._increment, yesterday, "", "pixiv", "subscription", "success", (private,)
    )
    await asyncio.to_thread(
        stats._increment, today, "", "new-platform", "subscription", "failure", (private,)
    )

    for session in (None, private):
        snapshot = stats._snapshot(today.date(), 7, session)
        assert snapshot.totals["subscription"].total == 2
        assert set(snapshot.subscriptions()) == {"pixiv", "new-platform"}
        assert snapshot.subscription_hours[8] == {"new-platform": 1}
        assert sum(sum(hour.values()) for hour in snapshot.subscription_hours) == 1
        assert snapshot.subscription_dates == {
            yesterday.date(): {"pixiv": 1},
            today.date(): {"new-platform": 1},
        }
        from core.stats_render import _platform_colors
        platforms = sorted(snapshot.subscriptions())
        colors = _platform_colors(platforms)
        assert len(set(colors)) == len(platforms)
        assert colors == _platform_colors(platforms)
        assert _platform_colors(["pixiv"])[0] == colors[platforms.index("pixiv")]
        output = tmp_path / f"trend-{session is None}.png"
        render_stats(
            snapshot, {}, output, Path(__file__).parents[1] / "core/resources/HYSongYunLangHeiW-1.ttf",
            top_targets=10, mask_targets=True,
        )
        with Image.open(output) as image:
            assert image.height > 1800


@pytest.mark.asyncio
async def test_preview_success_and_download_failure_are_independent(tmp_path):
    from core.data import ParseResult, Platform, VideoContent
    from core.exception import DownloadException
    from core.sender import MessageSender

    async def download():
        raise DownloadException("模拟下载超时")

    stats = Stats(tmp_path / "stats.sqlite3", ZoneInfo("UTC"), enabled=True, retention_days=0)
    config = SimpleNamespace(
        stats=stats, forward_threshold=5, show_download_fail_tip=False, parser=SimpleNamespace(),
    )
    renderer = SimpleNamespace(render_card=AsyncMock(return_value=tmp_path / "preview.png"))
    result = ParseResult(
        platform=Platform("bilibili", "B 站"),
        contents=[VideoContent(asyncio.create_task(download()))],
    )
    event = SimpleNamespace(
        unified_msg_origin="chat-a", send=AsyncMock(), chain_result=lambda segments: segments,
    )
    sender = MessageSender(config, renderer)
    assert await sender.send_parse_result(event, result)
    event.send.assert_awaited_once()
    snapshot = await stats.snapshot(1, "chat-a")
    assert snapshot.totals["download"].failures() == "1 / 1"
    assert snapshot.totals["send"].failures() == "0 / 1"


@pytest.mark.asyncio
@pytest.mark.parametrize("show_tip", [True, False])
@pytest.mark.parametrize(
    "download_error, expected_outcome, expected_tip",
    [
        (DurationLimitException, "skipped", "此项媒体超过插件配置的「资源最大时长」（15 分钟），已跳过下载\n"),
        (SizeLimitException, "skipped", "此项媒体超过插件配置的「资源最大大小」（90 MB），已跳过下载\n"),
        (DownloadConnectionRefusedException, "failure", "连接音视频服务器时被拒绝，已跳过此项媒体\n"),
        (DownloadException, "failure", "此项媒体下载失败\n"),
    ],
)
async def test_media_download_tip(tmp_path, show_tip, download_error, expected_outcome, expected_tip):
    from core.data import ParseResult, Platform, VideoContent
    from core.sender import MessageSender

    async def download():
        raise download_error

    stats = SimpleNamespace(record=AsyncMock())
    config = SimpleNamespace(
        stats=stats, forward_threshold=5, show_download_fail_tip=show_tip,
        source_max_minute=15, source_max_size=90, parser=SimpleNamespace(),
    )
    renderer = SimpleNamespace(render_card=AsyncMock(return_value=tmp_path / "preview.png"))
    result = ParseResult(
        platform=Platform("bilibili", "B 站"),
        contents=[VideoContent(asyncio.create_task(download()))],
    )
    event = SimpleNamespace(
        unified_msg_origin="chat-a", send=AsyncMock(), chain_result=lambda segments: segments,
    )

    assert await MessageSender(config, renderer).send_parse_result(event, result)

    stats.record.assert_any_await("download", expected_outcome, "bilibili", "chat-a")
    assert event.send.await_count == (2 if show_tip else 1)
    if show_tip:
        tip, = event.send.await_args.args[0]
        assert tip.text == expected_tip


@pytest.mark.asyncio
@pytest.mark.parametrize("show_tip, has_valid_image", [(True, True), (True, False), (False, True)])
async def test_image_size_limit_tip_is_sent_once_per_result(tmp_path, show_tip, has_valid_image):
    from astrbot.core.message.components import Image as ImageSegment, Plain

    from core.data import GraphicsContent, ImageContent, ParseResult, Platform, SendGroup
    from core.sender import MessageSender

    async def download_oversized_image():
        raise SizeLimitException

    valid_images = [ImageContent(tmp_path / "image.jpg")] if has_valid_image else []
    result = ParseResult(
        platform=Platform("bilibili", "B 站"),
        send_groups=[
            SendGroup(contents=[ImageContent(asyncio.create_task(download_oversized_image()))]),
            SendGroup(
                contents=[GraphicsContent(asyncio.create_task(download_oversized_image())), *valid_images],
                render_card=False,
            ),
        ],
    )
    stats = SimpleNamespace(record=AsyncMock())
    config = SimpleNamespace(
        stats=stats, forward_threshold=5, show_download_fail_tip=show_tip,
        source_max_size=10, parser=SimpleNamespace(),
    )
    renderer = SimpleNamespace(render_card=AsyncMock(return_value=tmp_path / "preview.png"))
    event = SimpleNamespace(
        unified_msg_origin="chat-a", send=AsyncMock(), chain_result=lambda segments: segments,
    )

    assert await MessageSender(config, renderer).send_parse_result(event, result)

    sent_segments = [seg for send_call in event.send.await_args_list for seg in send_call.args[0]]
    assert sum(isinstance(seg, ImageSegment) for seg in sent_segments) == (2 if has_valid_image else 1)
    assert sum(isinstance(seg, Plain) for seg in sent_segments) == int(show_tip)
    if show_tip:
        assert sent_segments[-1].text == "2 张图片超过插件配置的「资源最大大小」（10 MB），已跳过下载"
    assert stats.record.await_args_list.count(
        call("download", "skipped", "bilibili", "chat-a")
    ) == 2


@pytest.mark.asyncio
async def test_pixiv_subscription_empty_response_succeeds(tmp_path):
    from core.parsers.pixiv import PixivParser

    stats = Stats(tmp_path / "stats.sqlite3", ZoneInfo("UTC"), enabled=True, retention_days=0)
    parser = object.__new__(PixivParser)
    parser.cfg = SimpleNamespace(stats=stats)
    response = AsyncMock(side_effect=[{"illusts": []}, {"error": "mock error"}, RuntimeError])
    await parser._fetch_subscription_page(response(), "illusts", {"test:FriendMessage:10"})
    await parser._fetch_subscription_page(response(), "illusts")
    with pytest.raises(RuntimeError):
        await parser._fetch_subscription_page(response(), "illusts")
    snapshot = await stats.snapshot(1, None)
    assert snapshot.totals["subscription"].success == 1
    assert snapshot.totals["subscription"].failure == 2
    local = await stats.snapshot(1, "test:FriendMessage:10")
    assert local.subscriptions()["pixiv"].total == 1
