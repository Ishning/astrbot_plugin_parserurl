import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from astrbot.core.config.astrbot_config import AstrBotConfig
from core import config as config_module
from core.config import PluginConfig
from core.font_presets import download_font_presets


def make_config(tmp_path, schema, parser):
    raw = AstrBotConfig(
        config_path=str(tmp_path / "config.json"),
        schema=schema,
    )
    raw["parsers_template"] = [parser]
    return raw


@pytest.mark.parametrize(
    "proxy,emoji_proxy,parser_proxy,enabled,affected",
    [
        ("", True, True, True, ["emoji", "bilibili"]),
        ("  ", False, True, True, ["bilibili"]),
        ("", True, True, False, ["emoji"]),
        ("", False, False, True, []),
        ("http://proxy.example:8080", True, True, True, []),
    ],
)
def test_proxy_warning_on_config_load_only(
    monkeypatch, tmp_path, proxy, emoji_proxy, parser_proxy, enabled, affected
):
    schema = json.loads((Path(__file__).parents[1] / "_conf_schema.json").read_text())
    parser = {
        key: value["default"]
        for key, value in schema["parsers_template"]["templates"]["bilibili"]["items"].items()
        if "default" in value
    }
    parser.update(__template_key="bilibili", enable=enabled, use_proxy=parser_proxy)
    raw = make_config(tmp_path, schema, parser)
    raw["network_settings"]["proxy"] = proxy
    raw["emoji_settings"]["parser_emoji_use_proxy"] = emoji_proxy
    warning = MagicMock()
    monkeypatch.setattr(config_module.logger, "warning", warning)
    monkeypatch.setattr(config_module.StarTools, "get_data_dir", lambda _: tmp_path)
    monkeypatch.setattr(config_module, "get_astrbot_plugin_path", lambda: str(tmp_path))
    context = MagicMock()
    context.get_config.return_value = {}
    config = PluginConfig(raw, context)
    notices = [
        call.args[0] for call in warning.call_args_list
        if "全局 proxy 地址为空" in call.args[0]
    ]
    assert len(notices) == bool(affected)
    if affected:
        assert notices[0].endswith("、".join(affected))
    for _ in range(3):
        assert config.proxy == (proxy.strip() or None)
    assert len(warning.call_args_list) == (1 if affected else 0)


def test_emoji_defaults_match_schema_for_existing_config(monkeypatch, tmp_path):
    schema = json.loads((Path(__file__).parents[1] / "_conf_schema.json").read_text())
    parser = {
        "__template_key": "bilibili",
        **{
            key: value["default"]
            for key, value in schema["parsers_template"]["templates"]["bilibili"]["items"].items()
            if "default" in value
        },
    }
    raw = make_config(tmp_path, schema, parser)
    raw.pop("emoji_settings")
    raw.save_config()
    raw = AstrBotConfig(config_path=raw.config_path, schema=schema)
    monkeypatch.setattr(config_module.StarTools, "get_data_dir", lambda _: tmp_path)
    monkeypatch.setattr(config_module, "get_astrbot_plugin_path", lambda: str(tmp_path))
    context = MagicMock()
    context.get_config.return_value = {}
    config = PluginConfig(raw, context)
    for key in ("parser_emoji_cdn", "parser_emoji_style", "parser_emoji_use_proxy"):
        assert getattr(config, key) == schema["emoji_settings"]["items"][key]["default"]


def test_grouped_config_migrates_and_persists(monkeypatch, tmp_path):
    schema = json.loads((Path(__file__).parents[1] / "_conf_schema.json").read_text())
    legacy_values = {
        "whitelist": ["test-session"],
        "blacklist": ["blocked-session"],
        "arbiter": False,
        "debounce_interval": 0,
        "source_max_size": 120,
        "source_max_minute": 20,
        "download_timeout": 400,
        "download_retry_times": 0,
        "audio_to_file": False,
        "forward_threshold": 5,
        "show_download_fail_tip": False,
        "common_timeout": 30,
        "proxy": "http://proxy.example:8080",
        "parser_emoji_cdn": [],
        "parser_emoji_style": "apple",
        "parser_emoji_use_proxy": True,
        "clean_cron": "",
    }
    parser = {
        "__template_key": "bilibili", "enable": True,
        "use_proxy": False, "cookies": "",
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**legacy_values, "parsers_template": [parser]}))
    raw = AstrBotConfig(config_path=str(path), schema=schema)
    monkeypatch.setattr(config_module.StarTools, "get_data_dir", lambda _: tmp_path)
    monkeypatch.setattr(config_module, "get_astrbot_plugin_path", lambda: str(tmp_path))
    context = MagicMock()
    context.get_config.return_value = {}
    config = PluginConfig(raw, context)

    grouped_fields = {
        key: group
        for group, item in schema.items()
        if item["type"] == "object"
        for key in item["items"]
    }
    default_groups = ("stats_settings", "font_settings")
    assert set(grouped_fields) == set(legacy_values).union(
        *(schema[group]["items"] for group in default_groups)
    )
    for group in default_groups:
        for key, item in schema[group]["items"].items():
            assert getattr(config, key) == raw[group][key] == item["default"]
    for key in legacy_values:
        group = grouped_fields[key]
        assert getattr(config, key) == legacy_values[key]
        assert raw[group][key] == legacy_values[key]
        assert raw[key] == schema[group]["items"][key]["default"]
    assert config.max_size == 120 * 1024 * 1024
    assert config.max_duration == 20 * 60

    config.add_blacklist("new-session")
    config.forward_threshold = 2
    font_files = [
        "files/font_settings/fallback_font_files/Test.ttf",
        "files/font_settings/fallback_font_files/Test.otf",
    ]
    preferred = font_files[::-1]
    config.fallback_font_files = font_files
    config.preferred_font_files = [
        *preferred,
        "files/font_settings/fallback_font_files/Removed.ttf",
    ]
    config.save_config()
    reloaded = AstrBotConfig(config_path=str(path), schema=schema)
    config = PluginConfig(reloaded, context)
    assert config.blacklist == ["blocked-session", "new-session"]
    assert config.forward_threshold == 2
    assert config.fallback_font_files == font_files
    assert config.preferred_font_files == preferred
    font_item = reloaded.schema["font_settings"]["items"]["preferred_font_files"]
    assert font_item["options"] == font_files
    assert font_item["labels"] == ["Test.ttf", "Test.otf"]
    saved = json.loads(path.read_text(encoding="utf-8-sig"))
    assert saved["font_settings"]["preferred_font_files"] == preferred
    assert reloaded["parsers_template"] == [parser]


@pytest.mark.asyncio
async def test_cached_font_preset_is_selectable_next_to_uploads(monkeypatch, tmp_path):
    schema = json.loads((Path(__file__).parents[1] / "_conf_schema.json").read_text())
    parser = {
        "__template_key": "bilibili", "enable": False, "use_proxy": False, "cookies": "",
    }
    raw = make_config(tmp_path, schema, parser)
    upload = "files/font_settings/fallback_font_files/Custom.ttf"
    preset = "files/font_settings/presets/notosanskr/NotoSansKR[wght].ttf"
    target = tmp_path / preset
    target.parent.mkdir(parents=True)
    target.write_bytes(b"preset")
    raw["font_settings"]["fallback_font_files"] = [upload]
    raw["font_settings"]["preferred_font_files"] = [preset, upload]
    monkeypatch.setattr(config_module.StarTools, "get_data_dir", lambda _: tmp_path)
    context = MagicMock()
    context.get_config.return_value = {}

    config = PluginConfig(raw, context)
    assert config.preferred_font_files == [preset, upload]
    item = raw.schema["font_settings"]["items"]["preferred_font_files"]
    assert item["options"] == [upload, preset]
    download = MagicMock(side_effect=AssertionError("cached font should not download"))
    monkeypatch.setattr("core.font_presets._download_font", download)
    await download_font_presets(tmp_path, ["ko"], proxy=None)
    download.assert_not_called()
