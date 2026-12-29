import re
import sys
from datetime import timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from astrbot.core.message.components import Image, Plain
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_parserurl.core.data import ParseResult, Platform
from astrbot_plugin_parserurl.core import debounce as debounce_module
from astrbot_plugin_parserurl.core.debounce import Debouncer
from astrbot_plugin_parserurl.main import ParserPlugin


@pytest.mark.asyncio
@pytest.mark.parametrize("qq_group", [False, True])
async def test_debounce_notice_on_duplicate_link_and_resource(tmp_path, monkeypatch, qq_group):
    now = 1704067200.2
    monkeypatch.setattr(debounce_module, "time", SimpleNamespace(time=lambda: now))
    plugin = object.__new__(ParserPlugin)
    plugin.cfg = SimpleNamespace(
        whitelist=[], blacklist=[], debounce_interval=300, timezone=timezone.utc,
        stats=SimpleNamespace(record=AsyncMock()),
    )
    plugin.debouncer = Debouncer(plugin.cfg)
    platform = Platform("bilibili", "B站")
    result = ParseResult(platform=platform, url="https://example.com/a")
    parser = SimpleNamespace(platform=platform, parse=AsyncMock(return_value=result))
    plugin.parser_map = {"example.com": parser}
    plugin.key_pattern_list = [("example.com", re.compile(r"example\.com/[ab]"))]
    plugin.sender = SimpleNamespace(send_parse_result=AsyncMock())
    card = tmp_path / "notice.png"
    plugin.renderer = SimpleNamespace(render_card=AsyncMock(return_value=card))
    event = SimpleNamespace(
        unified_msg_origin="test-session",
        message_str="example.com/a",
        get_messages=lambda: [Plain("link")],
        get_self_id=lambda: "1",
        send=AsyncMock(),
        chain_result=lambda segments: segments,
        plain_result=lambda message: [Plain(message)],
    )
    if qq_group:
        group_event = MagicMock(spec=AiocqhttpMessageEvent)
        group_event.configure_mock(**vars(event))
        group_event.is_private_chat.return_value = False
        group_event.message_obj = SimpleNamespace(
            raw_message={"message_id": 1, "time": 1704067200, "self_id": 1}
        )
        group_event.bot = SimpleNamespace(set_msg_emoji_like=AsyncMock())
        plugin.arbiter = SimpleNamespace(compete=AsyncMock(return_value=True))
        event = group_event
        actions = Mock()
        actions.attach_mock(event.send, "send")
        actions.attach_mock(event.bot.set_msg_emoji_like, "emoji")

    await plugin.on_message(event)
    assert parser.parse.await_count == 1
    assert plugin.sender.send_parse_result.await_count == 1
    event.send.assert_not_awaited()

    now += 10
    if qq_group:
        event.message_obj.raw_message["message_id"] = 2
    await plugin.on_message(event)
    assert parser.parse.await_count == 1
    notice = plugin.renderer.render_card.await_args.args[0]
    assert notice.extra["warning"] == "防抖提示"
    assert "跳过重复解析" in notice.text
    assert notice.extra_info is None
    assert notice.extra["bold_info"] == "可在 00点05分01秒 后重新发送尝试"
    assert isinstance(event.send.await_args.args[0][0], Image)
    if qq_group:
        assert actions.mock_calls[-2:] == [
            call.send(event.send.await_args.args[0]),
            call.emoji(message_id=2, emoji_id=10060, emoji_type="2", set=True),
        ]

    event.message_str = "example.com/b"
    now += 10
    if qq_group:
        event.message_obj.raw_message["message_id"] = 3
    await plugin.on_message(event)
    assert parser.parse.await_count == 2
    assert plugin.sender.send_parse_result.await_count == 1
    assert "跳过重复发送" in plugin.renderer.render_card.await_args.args[0].text
    assert "可在 00点05分21秒 后重新发送尝试" in (
        plugin.renderer.render_card.await_args.args[0].extra["bold_info"]
    )
    assert isinstance(event.send.await_args.args[0][0], Image)
    if qq_group:
        assert actions.mock_calls[-3:] == [
            call.emoji(message_id=3, emoji_id=424, emoji_type="1", set=True),
            call.send(event.send.await_args.args[0]),
            call.emoji(message_id=3, emoji_id=10060, emoji_type="2", set=True),
        ]

    plugin.renderer.render_card.return_value = None
    now += 10
    await plugin.on_message(event)
    assert "跳过重复解析" in event.send.await_args.args[0][0].text
    assert "可在 00点05分21秒 后重新发送尝试" in event.send.await_args.args[0][0].text
    assert "当前防抖时间" not in event.send.await_args.args[0][0].text

    plugin.debouncer.interval = 0
    await plugin.on_message(event)
    assert parser.parse.await_count == 3
    assert plugin.sender.send_parse_result.await_count == 2
    assert event.send.await_count == 3
    assert plugin.cfg.stats.record.await_args_list == [
        call("parse", "success", "bilibili", "test-session"),
    ] * 3


def test_debounce_expires_at_original_time(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(debounce_module, "time", SimpleNamespace(time=lambda: now))
    debouncer = Debouncer(SimpleNamespace(debounce_interval=60))

    assert not debouncer.hit_link("session", "link")
    now = 1030.0
    assert debouncer.hit_link("session", "link")
    assert debouncer.retry_at("session", "link") == 1060.0
    now = 1060.0
    assert not debouncer.hit_link("session", "link")
