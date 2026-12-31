from __future__ import annotations

import json
from pathlib import Path
import zoneinfo
from collections.abc import Mapping, MutableMapping
from copy import deepcopy
from types import MappingProxyType, UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from astrbot.api import logger
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.star.context import Context
from astrbot.api.star import StarTools
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_path

from .font_presets import PRESET_FONT_FILES, download_font_presets, preset_font_path


class ConfigNode:
    """
    配置节点, 把 dict 变成强类型对象。

    规则：
    - schema 来自子类类型注解
    - 声明字段：读写，写回底层 dict
    - 未声明字段和下划线字段：仅挂载属性，不写回
    - 支持 ConfigNode 多层嵌套（lazy + cache）
    """

    _SCHEMA_CACHE: dict[type, dict[str, type]] = {}
    _FIELDS_CACHE: dict[type, set[str]] = {}

    @classmethod
    def _schema(cls) -> dict[str, type]:
        return cls._SCHEMA_CACHE.setdefault(cls, get_type_hints(cls))

    @classmethod
    def _fields(cls) -> set[str]:
        return cls._FIELDS_CACHE.setdefault(
            cls,
            {k for k in cls._schema() if not k.startswith("_")},
        )

    @staticmethod
    def _is_optional(tp: type) -> bool:
        if get_origin(tp) in (Union, UnionType):
            return type(None) in get_args(tp)
        return False

    def __init__(self, data: MutableMapping[str, Any]):
        object.__setattr__(self, "_data", data)
        object.__setattr__(self, "_children", {})
        for key, tp in self._schema().items():
            if key.startswith("_"):
                continue
            if key in self._field_data(key):
                continue
            if hasattr(self.__class__, key):
                continue
            if self._is_optional(tp):
                continue
            logger.warning(f"[config:{self.__class__.__name__}] 缺少字段: {key}")

    def _field_data(self, key: str) -> MutableMapping[str, Any]:
        return self._data

    def __getattr__(self, key: str) -> Any:
        if key in self._fields():
            value = self._field_data(key).get(key)
            tp = self._schema().get(key)

            if isinstance(tp, type) and issubclass(tp, ConfigNode):
                children: dict[str, ConfigNode] = self.__dict__["_children"]
                if key not in children:
                    if not isinstance(value, MutableMapping):
                        raise TypeError(
                            f"[config:{self.__class__.__name__}] "
                            f"字段 {key} 期望 dict，实际是 {type(value).__name__}"
                        )
                    children[key] = tp(value)
                return children[key]

            return value

        if key in self.__dict__:
            return self.__dict__[key]

        raise AttributeError(key)

    def __setattr__(self, key: str, value: Any) -> None:
        if key in self._fields():
            self._field_data(key)[key] = value
            return
        object.__setattr__(self, key, value)

    def raw_data(self) -> Mapping[str, Any]:
        """
        底层配置 dict 的只读视图
        """
        return MappingProxyType(self._data)

    def save_config(self) -> None:
        """
        保存配置到磁盘（仅允许在根节点调用）
        """
        if not isinstance(self._data, AstrBotConfig):
            raise RuntimeError(
                f"{self.__class__.__name__}.save_config() 只能在根配置节点上调用"
            )
        self._data.save_config()


class ConfigNodeContainer:
    """
    配置节点容器, 把 list 的 dict 变成 dict 的对象集合。

    - nodes: list[dict[str, Any]]
    - item_cls 用于包装 dict 成强类型节点
    - key_name 作为属性名访问, 默认为 "__template_key"
    """

    def __init__(
        self,
        nodes: list[dict[str, Any]],
        item_cls: type[ConfigNode],
        key_name="__template_key",
    ):
        self._nodes: dict[str, ConfigNode] = {}
        for node in nodes:
            key = node.get(key_name)
            if not key:
                logger.warning(f"[node] 缺少 {key_name}，已跳过")
                continue
            if key in self._nodes:
                logger.warning(f"[node] {key} 重复配置，已覆盖")
            self._nodes[key] = item_cls(node)

    def __getattr__(self, name: str) -> ConfigNode:
        if name in self._nodes:
            return self._nodes[name]
        raise AttributeError(name)

    def __iter__(self):
        return iter(self._nodes.values())

    def keys(self):
        return self._nodes.keys()

    def items(self):
        return self._nodes.items()


# ================ 插件自定义配置 ==================


class ParserItem(ConfigNode):
    __template_key: str
    enable: bool
    use_proxy: bool
    cookies: str | None
    show_body_text: bool | None
    video_send_mode: str | None
    video_codecs_list: list[str] | None
    video_quality: str | None

    #bilibili订阅相关，后续有其他可以再添加
    sub_enable: bool | None
    sub_interval: int | None
    sub_delay: int | None
    platform_name: list[str] | None
    platform_botid: list[str] | None
    sub_uids_users: list[str] | None
    # Pixiv 配置相关
    refresh_token: str | None
    nsfw_mode: str | None
    nsfw_blur_strength: int | None
    max_manga_pages: int | None
    ranking_list: bool | None
    ranking_list_R18: bool | None
    ranking_send_times: str | None
    ranking_top_n: int | None
    # 维护的榜单订阅持久化数据（不作为常规项）
    ranking_subscriptions: list[str] | None
    only_previewCard: bool | None
    ignore_lottery: bool | None
    ignore_lottery_content: list[str] | None

    #控制预览卡片是否显示详细信息
    show_preview_detail: bool | None

    @property
    def name(self) -> str:
        return self._data.get("__template_key")


class ParserConfig(ConfigNodeContainer):
    acfun: ParserItem
    bilibili: ParserItem
    douyin: ParserItem
    instagram: ParserItem
    kuaishou: ParserItem
    ncm: ParserItem
    nga: ParserItem
    tiktok: ParserItem
    twitter: ParserItem
    weibo: ParserItem
    xiaoheihe: ParserItem
    zhihu: ParserItem
    xhs: ParserItem
    youtube: ParserItem
    pixiv: ParserItem

    def __init__(self, nodes: list[dict[str, Any]]):
        super().__init__(nodes, item_cls=ParserItem)

    def platforms(self) -> list[str]:
        return list(self._nodes.keys())

    def enabled_platforms(self) -> list[str]:
        return [k for k, v in self._nodes.items() if getattr(v, "enable", True)]


class PluginConfig(ConfigNode):
    whitelist: list[str]
    blacklist: list[str]

    arbiter: bool
    debounce_interval: int

    source_max_size: int
    source_max_minute: int

    audio_to_file: bool
    forward_threshold: int

    show_download_fail_tip: bool
    download_timeout: int
    download_retry_times: int
    common_timeout: int

    proxy: str | None
    fallback_font_files: list[str]
    font_download_presets: list[str]
    preferred_font_files: list[str]
    parser_emoji_cdn: list[str]
    parser_emoji_style: str
    parser_emoji_use_proxy: bool

    clean_cron: str
    stats_enabled: bool
    stats_schedule_enabled: bool
    stats_schedule_targets: list[str]
    stats_schedule_hour: int
    stats_retention_days: int
    stats_max_days: int
    stats_top_targets: int
    stats_mask_targets: bool

    parsers_template: list[dict[str, Any]]

    _plugin_name = "astrbot_plugin_parserurl"

    def __init__(self, config: AstrBotConfig, context: Context):
        self._field_groups = {
            field: group
            for group, item in config.schema.items()
            if item["type"] == "object"
            for field in item["items"]
        }
        self._migrate_grouped_config(config)
        super().__init__(config)
        self.context = context
        self.admins_id = self.context.get_config().get("admins_id", [])

        # ---------- 派生字段 ----------
        self.proxy = (self.proxy or "").strip() or None
        self.max_duration = self.source_max_minute * 60
        self.max_size = self.source_max_size * 1024 * 1024

        tz = context.get_config().get("timezone")
        self.timezone = (
            zoneinfo.ZoneInfo(tz) if tz else zoneinfo.ZoneInfo("Asia/Shanghai")
        )

        # ---------- 路径 ----------
        self.data_dir = StarTools.get_data_dir(self._plugin_name)
        self.plugin_dir = Path(get_astrbot_plugin_path()) / self._plugin_name
        self.cache_dir = self.data_dir / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cookie_dir = self.data_dir / "cookies"
        self.cookie_dir.mkdir(parents=True, exist_ok=True)
        self.default_template_file = self.plugin_dir / "default_template.json"
        font_options = self._set_font_options(config)
        preferred = [path for path in self.preferred_font_files if path in font_options]
        if preferred != self.preferred_font_files:
            self.preferred_font_files = preferred
            config.save_config()

        # ---------- Parser ----------
        if not self.parsers_template:
            self.parsers_template[:] = self.load_parser_template(
                self.default_template_file
            )
            self.save_config()

        self.parser = ParserConfig(self.parsers_template)
        self._warn_empty_proxy()

    def _field_data(self, key: str) -> MutableMapping[str, Any]:
        group = self._field_groups.get(key)
        return self._data[group] if group else super()._field_data(key)

    async def prepare_font_presets(self) -> None:
        await download_font_presets(self.data_dir, self.font_download_presets, self.proxy)
        self._set_font_options(self._data)

    def _set_font_options(self, config: AstrBotConfig) -> list[str]:
        item = config.schema["font_settings"]["items"]["preferred_font_files"]
        labels = {path: Path(path).name for path in self.fallback_font_files}
        for filename in PRESET_FONT_FILES.values():
            path = preset_font_path(filename)
            if (self.data_dir / path).is_file():
                labels[path.as_posix()] = f"{filename}（预设）"
        item["options"] = list(labels)
        item["labels"] = list(labels.values())
        return item["options"]

    def _migrate_grouped_config(self, config: AstrBotConfig) -> None:
        """迁移 AstrBot 保留的旧顶层字段，避免重载时覆盖新配置。"""
        changed = False
        for key, group in self._field_groups.items():
            default = config.schema[group]["items"][key]["default"]
            if key not in config or config[key] == default:
                continue
            if config[group][key] == default:
                config[group][key] = config[key]
            config[key] = deepcopy(default)
            changed = True
        if changed:
            config.save_config()

    def _warn_empty_proxy(self) -> None:
        """配置加载时统一提示，避免各解析请求重复告警"""
        if self.proxy:
            return
        affected = ["emoji"] if self.parser_emoji_use_proxy else []
        for name in self.parser.enabled_platforms():
            if getattr(self.parser, name).use_proxy:
                affected.append(name)
        if affected:
            logger.warning(
                "全局 proxy 地址为空，以下模块已开启代理，将继续直连："
                + "、".join(affected)
            )

    @staticmethod
    def load_parser_template(file: Path) -> list[dict[str, Any]]:
        try:
            with file.open(encoding="utf-8-sig") as f:
                template = json.load(f)
                logger.info(f"[parser] 加载模板成功: {file}")
                return template
        except Exception as e:
            logger.error(f"[parser] 加载模板失败: {e}")
            return []

    def add_blacklist(self, umo: str):
        if umo not in self.blacklist:
            self.blacklist.append(umo)
            self.save_config()

    def remove_blacklist(self, umo: str):
        if umo in self.blacklist:
            self.blacklist.remove(umo)
            self.save_config()
