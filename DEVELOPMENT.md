# 开发指南

本文面向维护 `astrbot_plugin_parserurl` 和接入新平台的开发者。项目结构和协作约定见 [AGENTS.md](AGENTS.md)，面向使用者的命令和配置见 [README.md](README.md)。

## 开发环境

准备与 AstrBot 兼容的 Python 环境。插件代码按 Python 3.10+ 编写，声明的最低 AstrBot 版本为 4.5.2，运行时 Python 版本以所使用的 AstrBot 版本为准。将本项目放在 AstrBot 的 `data/plugins/astrbot_plugin_parserurl` 下，或将该路径链接到开发仓库。激活 AstrBot 的 Python 环境后，在插件根目录执行以下命令。[版本声明](metadata.yaml) · [插件依赖](requirements.txt)

```bash
python -m pip install -r requirements.txt pytest pytest-asyncio
python -m pytest -q
```

平台回归测试放在 `tests/parsers/`，优先用模拟响应、模拟下载任务和测试凭证覆盖成功、失败与回退路径。本地测试通过后，将插件加载到 AstrBot 验证真实消息入口、媒体分批发送、统计卡片和插件重载。涉及定时或订阅的改动应检查任务在重载后能恢复，并在卸载时取消。[平台测试示例](tests/parsers/test_bilibili.py) · [统计测试](tests/test_stats.py) · [调度测试](tests/test_stats_schedule.py)

## 插件架构

```mermaid
flowchart TD
    Chat["聊天消息"] --> Entry["ParserPlugin.on_message"]
    Entry --> Route["链接匹配、仲裁、链接防抖"]
    Route --> Parse["BaseParser.parse 与平台路由"]
    Parse --> Resource["资源防抖"]
    Resource --> Sender["MessageSender"]
    Poll["平台订阅任务"] --> Fetch["获取订阅信息和筛选更新"]
    Fetch --> Sender
    Sender --> Card["Renderer 与媒体文件"]
    Sender --> Adapter["AstrBot 消息适配器"]
    Parse -. "解析结果" .-> Stats["Stats · SQLite"]
    Fetch -. "订阅获取结果" .-> Stats
    Sender -. "下载和发送结果" .-> Stats
    Report["统计命令和定时任务"] --> Stats
    Report --> StatsImage["Pillow 统计卡片"]
    StatsImage --> Adapter
```

| 模块 | 职责 |
| --- | --- |
| [main.py](main.py) | 管理插件生命周期，注册命令和解析器，处理消息筛选、仲裁、防抖和发送入口。 |
| [core/parsers/](core/parsers/) | 平台解析器和订阅任务。基类负责路由和通用构造方法，平台代码负责请求和归一化响应。 |
| [core/data.py](core/data.py)、[core/download.py](core/download.py) | 共享的 `ParseResult` 和媒体组件，以及媒体下载和缓存。 |
| [core/sender.py](core/sender.py)、[core/render.py](core/render.py) | 规划发送顺序、取得媒体文件、绘制帖子卡片和发送消息。 |
| [core/config.py](core/config.py)、[_conf_schema.json](_conf_schema.json) | 配置读取、平台模板定义和默认值。 |
| [core/stats.py](core/stats.py)、[core/stats_commands.py](core/stats_commands.py)、[core/stats_schedule.py](core/stats_schedule.py)、[core/stats_render.py](core/stats_render.py) | 记录与聚合统计，处理查询和定时任务，并用 Pillow 绘制统计卡片。 |

插件通过 `StarTools.get_data_dir()` 将 `cfg.data_dir` 指向 AstrBot 根目录下的 `data/plugin_data/astrbot_plugin_parserurl/`，用于存放缓存、凭证、订阅状态和统计数据库。统计数据库位于该目录下的 `stats/stats.sqlite3`，由插件生命周期管理。统计图写入 `cfg.cache_dir`，随缓存清理。 [路径配置](core/config.py) · [解析统计功能说明](doc/PARSER_STATS_PLAN.md)

### 插件文件结构

```text
astrbot_plugin_parserurl/
├── main.py                  # 插件入口、消息监听和命令
├── metadata.yaml            # 插件元数据和 AstrBot 版本要求
├── _conf_schema.json        # 后台配置和平台模板定义
├── default_template.json    # 初始平台配置
├── requirements.txt         # 插件依赖
├── core/
│   ├── config.py            # 配置读取和持久化
│   ├── data.py              # 解析结果和媒体组件
│   ├── arbiter.py           # 群聊多 Bot 解析仲裁
│   ├── debounce.py          # 链接和资源防抖
│   ├── download.py          # 媒体下载
│   ├── render.py            # 帖子卡片渲染
│   ├── sender.py            # 聊天回复和主动推送
│   ├── clean.py             # 缓存目录清理
│   ├── stats.py             # SQLite 计数和聚合
│   ├── stats_commands.py    # 统计查询和回复
│   ├── stats_schedule.py    # 统计定时发送
│   ├── stats_render.py      # Pillow 统计卡片
│   ├── resources/           # 字体、平台图标和图片资源
│   └── parsers/
│       ├── __init__.py      # 导入并导出平台解析器
│       ├── base.py          # 路由和共享解析方法
│       ├── xhs.py           # 单文件平台示例
│       ├── bilibili/        # 多模块平台和订阅任务示例
│       └── pixiv/           # Pixiv 解析与订阅
├── tests/
│   ├── parsers/             # 各平台解析回归测试
│   ├── test_stats.py        # 统计口径与出图测试
│   └── test_stats_schedule.py # 定时任务与目标配置测试
├── README.md                # 使用说明
├── DEVELOPMENT.md          # 开发指南
└── CHANGELOG.md             # 更新日志
```

## 新增平台与统计接入

### 被动解析

1. 在 `core/parsers/` 实现 `BaseParser` 子类，声明 `Platform(name=..., display_name=...)`，用 `@handle(keyword, pattern)` 声明链接路由。为短链接使用 `parse_with_redirect()` 时，同时提供目标链接的路由。[解析器基类](core/parsers/base.py) · [实现示例](core/parsers/example.py)
2. 在 `core/parsers/__init__.py` 导入并导出解析器。为 `parsers_template.templates` 添加平台模板，检查 `ParserItem` 与 `ParserConfig` 的字段声明。若平台应随默认配置启用，补充 `default_template.json` 的初始条目。配置模板键与 `Platform.name` 保持一致。[解析器导入](core/parsers/__init__.py) · [配置定义](_conf_schema.json) · [默认平台条目](default_template.json)
3. 在路由方法中通过 `self.result(...)` 返回 `ParseResult`，优先用共享方法构造作者、图片和视频组件。平台解析失败时使用现有异常，供消息入口记录结果。[解析器基类](core/parsers/base.py) · [共享异常](core/exception.py)

经过常规聊天入口的解析自动计数。入口围绕外层 `parser.parse()` 记录一次成功或失败，短链内部重定向仍算一次解析。资源防抖发生在解析之后，已完成的解析照常计数。新增路由可直接复用入口和 `MessageSender`，由发送器记录媒体项的最终下载结果和实际发送请求。[聊天入口](main.py) · [发送器](core/sender.py)

`Platform.name` 是统计中使用的平台标识，`display_name` 用于卡片展示。维护现有平台时应保持标识稳定，以便新旧记录按同一平台聚合。

### 主动订阅

平台订阅任务负责拉取更新、判断是否需要推送和维护订阅目标。一次拉取开始前，用 `subscription_sessions(platforms, groups, users)` 从当时的推送配置生成目标会话集合。这里的 `platforms` 是 AstrBot 消息适配器实例 ID，`self.platform.name` 是内容平台标识。[会话映射和计数](core/stats.py)

在获取边界用 `track_outcome()` 记录 `subscription` 结果。下面是订阅协程中的接入片段，获取和响应检查由平台实现。

```python
sessions = subscription_sessions(platforms, groups, users)
async with track_outcome(
    getattr(self.cfg, "stats", None),
    "subscription",
    self.platform.name,
    subscription_targets=sessions,
) as set_outcome:
    response = await fetch_with_retry()
    if not is_valid_response(response):
        set_outcome("failure")
```

有效的空列表计为成功。请求异常会记失败并继续抛给原有处理逻辑，响应以错误对象返回时可显式标记失败。将内部重试放在计数边界内，只记录最终结果。一次获取对应多个订阅会话时，全局计一次，相关会话各计一次。批量获取覆盖多个订阅目标时，传入目标会话的并集。[B 站动态和直播轮询](core/parsers/bilibili/__init__.py) · [Pixiv 作品和榜单轮询](core/parsers/pixiv/__init__.py)

将要推送的内容构造成 `ParseResult`，调用 `MessageSender.send_proactive_msg()`。发送器按目标会话和实际发送请求统计订阅发送结果，并将其汇入总体发送指标。订阅轮询的获取次数显示在订阅区，聊天链接解析排行仍按被动解析次数排序。新增订阅平台会自动出现在有记录的统计卡片中，订阅趋势和今日 24 小时分布共用平台配色。[主动发送](core/sender.py) · [统计渲染](core/stats_render.py)

新增订阅时，至少验证同一次获取对应私聊和群聊、有效响应没有更新、获取最终失败，以及预览已发送但媒体发送失败的场景。订阅轮询任务和网络会话应随解析器关闭。[统计回归测试](tests/test_stats.py)
