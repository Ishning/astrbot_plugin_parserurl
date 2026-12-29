
<div align="center">

![:name](https://count.getloli.com/@astrbot_plugin_parserURL?name=astrbot_plugin_parserURL&theme=miku&padding=7&offset=0&align=top&scale=1&pixelated=1&darkmode=auto)

# astrbot_plugin_parserurl

_✨ 多链接解析器，支持订阅主动消息发送(具体支持平台查看下面说明) ✨_


[![License](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![AstrBot](https://img.shields.io/badge/AstrBot-3.4%2B-orange.svg)](https://github.com/Soulter/AstrBot)

</div>

## 📖 介绍
一款适用于Astrbot的多媒体解析插件并支持平台订阅相关用户并主动推送最新消息

修改与更新的`change log` 详情请看[更新日志](./CHANGELOG.md)

项目将持续维护，有什么新功能/错误/bug欢迎提issue或PR

当前支持的平台和类型：

**注意**：*插件的部分平台解析模块受市场规范默认没有开启，若需要开启使用则需用户在 Astrbot 后台管理页面选择本插件的插件配置，然后找到下面**解析器-添加条目**进行添加所需要的解析模块*

| 平台    | 触发的消息形态                    | 视频 | 图集 | 音频 | 订阅主动推送 |
| ------ | ----------------------------    | ---- | --- | --- | ------  |
| B 站    | av 号/BV 号/链接/短链/卡片/小程序，其中b站的番剧/电影版块内容解析因版权不会进行视频下载仅发送解析的预览卡片  | ✅​  | ✅​  | ✅​  | ✅​     |
| Pixiv   | 链接(作品/小说)，R-18相关内容默认关闭若需要开启则要用户手动打开相关开关。然后填入相关Cookie/Token(具体详见下面Pixiv相关说明)，开启使用时请勿随意传播R-18内容 | ✅​  | ✅​  | ✅​  | ✅​     |
| 抖音    | 链接(短视频/直播，支持分析短链接/PC网页链接)      | ✅​  | ✅​  | ❌️  |❌️      |
| 微博    | 链接(博文，视频，show, 文章)       | ✅​  | ✅​  | ❌️  |❌️      |
| 小红书  | 链接(含短链)/卡片                 | ✅​  | ✅​  | ❌️  |❌️      |
| 小黑盒  | 链接/卡片                        | ✅​  | ✅​  | ❌️  |❌️      |
| 知乎    | 链接/卡片                        | ✅​  | ✅​  | ❌️  |❌️      |
| 快手    | 链接(包含标准链接和短链)           | ✅​  | ✅​  | ❌️  |❌️      |
| acfun   | 链接                            | ✅​  | ❌️  | ❌️  |❌️      |
| youtube | 链接(含短链)                     | ✅​  | ❌️  | ✅​  |❌️      |
| tiktok  | 链接                            | ✅​  | ❌️  | ❌️  |❌️      |
| instagram | 链接                          | ✅​  | ✅​  | ❌️  |❌️      |
| twitter | 链接                            | ✅​  | ✅​  | ❌️  |❌️      |

本插件目标：凡是链接皆可解析！尽请期待更新（如果可以,请提交PR）

## 💿 安装
- **推荐**通过`插件市场-搜索市场插件`搜索插件名`astrbot_plugin_parserurl`点击安装
- 通过`插件市场-安装插件`可选择通过下载Github项目release压缩包安装或填入该项目GitHub链接地址`https://github.com/Ishning/astrbot_plugin_parserurl`安装
- 通过以下指令进行安装：
```shell
plugin i https://github.com/Ishning/astrbot_plugin_parserurl
```

## 🎉 指令
### 以下指令权限默认是ADMIN管理员，部分指令若有需要可以在AstrBot后台管理页面-插件-管理行为内进行自行的权限调整（所有人/仅管理员/仅群聊限管理员/跟随对话隔离）
### 全局
| 指令 | 权限(默认) | 说明 | 其它 |
| :---: | :---: | :---: | :---: |
| **开启解析** | ADMIN | 开启当前会话的解析功能 | 可在后管理的插件-管理行为自行自定义 |
| **关闭解析** | ADMIN | 关闭当前会话的解析功能 | 可在后管理的插件-管理行为自行自定义 |
| **解析统计 [天数]** | ADMIN | 查询当前私聊或群聊的解析和订阅统计 | 默认 7 天 |
| **全局解析统计 [天数]** | ADMIN | 查询全部会话的解析统计及订阅信息获取成功率 | 支持私聊和群聊，默认 7 天 |
| **开启解析统计 [小时]** | ADMIN | 每天定时发送当前群或私聊的统计卡片 | 整点发送，默认 21 点 |
| **关闭解析统计** | ADMIN | 取消当前群或私聊的定时发送 | 仍可手动查询 |

解析统计默认开启。统计保留天数可设为 0–365，默认 0（无限期保留）。全局会话排行默认用脱敏标签替代原始私聊用户 ID 和群聊 ID。关闭脱敏后，全局统计回复会附上号码安全提示。清理图片缓存时，统计数据库继续保存在插件数据目录的 `stats/` 下

后台「开启定时发送解析统计」默认开启，添加发送目标后才会推送。省略 `@小时` 时使用后台默认发送小时

| 目标 | 群聊示例 | 私聊示例 |
| --- | --- | --- |
| `default` 或唯一配置的机器人 | `g123456@19` | `u1234567@24` |
| 指定机器人 `bot1` | `bot1:GroupMessage:123456@12` | `bot1:FriendMessage:1234567@12` |

管理员可在目标会话内发送 `/开启解析统计 19`，将该会话及发送小时登记到后台目标列表。省略小时按 21 点登记。时间只接受 0–24 的整点小时，24 和 0 均表示午夜。`/关闭解析统计` 会从列表移除当前会话

解析成功率按链接解析的返回结果计算。媒体下载按单项最终结果计算，消息发送按实际请求计算并包含主动订阅推送。例如某个平台显示下载失败 `2 / 90`，表示 90 项媒体中有 2 项获取失败

会话图只显示归属于当前私聊或本群的 B 站、Pixiv 等平台订阅获取记录。一次获取被多个会话共享时，每个相关会话各计一次，全局按实际请求计一次。会话级订阅数据从更新后开始累积

订阅概览汇总各平台的获取次数、日均获取次数、主动发送成功率和失败数。发送成功率以实际推送请求为分母，独立的发送数据从本次更新后开始积累。平台明细按所查日期范围展示获取总数、成功数和失败数，今日 24 小时分布按插件时区展示当天的获取结果

*全局统计样图（模拟数据）*

<img width="40%" height="auto" alt="Image" src="https://github.com/Ishning/astrbot_plugin_parserurl_image/blob/main/PARSER_STATS_EXAMPLE.png?raw=true" />

订阅获取趋势按查询日期范围展示各平台的获取量，今日 24 小时分布沿用趋势图的平台配色

### B站
| 指令 | 权限(默认) | 说明 | 其它 |
| :---: | :---: | :---: | :---: |
| **blogin** | ADMIN | 扫码获取 B 站凭证 | `blogin`、`登录b站`，也可在后管理的插件-管理行为自行自定义 |
| **订阅up** | ADMIN | 订阅B站用户并进行主动推送至相关用户动态群内 | 可在后管理的插件-管理行为自行自定义 |
| **取消订阅up** | ADMIN | 取消B站用户动态更新主动推送至群内 | 可在后管理的插件-管理行为自行自定义 |
| **查询订阅up列表** | ADMIN | 查询订阅了哪些B站用户 | 可在后管理的插件-管理行为自行自定义 |
| **查询订阅up列表详细** | ADMIN | 查询订阅了哪些B站用户带上了发送至哪些人和群 | 可在后管理的插件-管理行为自行自定义 |
| **查询up直播状态** | ADMIN | 查询订阅的B站用户直播状态 | 可在后管理的插件-管理行为自行自定义 |

### Pixiv
| 指令 | 权限(默认) | 说明 | 其它 |
| :---: | :---: | :---: | :---: |
| **订阅pixiv用户** | ADMIN | 订阅Pixiv作者并主动推送相关用户等或群内 | 可在后管理的插件-管理行为自行自定义 |
| **取消订阅pixiv用户** | ADMIN | 取消订阅Pixiv作者并主动推送相关用户等或群内 | 可在后管理的插件-管理行为自行自定义 |
| **查询已订阅pixiv用户** | ADMIN | 查询订阅了哪些Pixiv作者 | 可在后管理的插件-管理行为自行自定义 |
| **订阅pixiv每日榜单** | ADMIN | 开启pixiv每日榜单推荐订阅 **指令后面可跟随自定义HH:MM时间,24h制** | 可在后管理的插件-管理行为自行自定义 |
| **取消订阅pixiv每日榜单** | ADMIN | 取消pixiv每日榜单推荐订阅 | 可在后管理的插件-管理行为自行自定义 |
| **查询pixiv每日榜单订阅** | ADMIN | 查询哪些用户或群订阅了每日榜单 | 可在后管理的插件-管理行为自行自定义 |
其它详见后台配置说明:后台配置说明

关于Pixiv后台配置相关Token获取说明，一些作品解析和订阅榜单需要填入相关Cookie/Token否则将无法获取图片内容。注意**相关Cookie/Token自行保管好，请勿随意泄露他人**：

1.网页登录 Cookie (cookies):

浏览器打开Pixiv首页，确保你已登陆。然后打开浏览器的开发人员工具并刷新页面。切换开发人员工具选项卡至网络(Network)，查看名称为`www.pixiv.net`这条请求点击它下拉找到Cookie将其整个复制填入该后台配置`网页登录 Cookie (cookies)`

<img src="https://github.com/Ishning/astrbot_plugin_parserurl_image/blob/main/1.png?raw=true" width="60%" alt="Image"/>

2.App API Refresh Token (refresh_token):

在你自己Python环境或者Astrbot运行环境下执行以下两条命令：
```bash
pip install gppt
gppt login --oauth --json
```
命令会输出相关内容跟随步骤操作即可。复制由Open this URL in your browser (it may have been opened for you)第一步给出的网址到浏览器打开，同时打开浏览器的开发人员工具后进入该网址，选择登陆。在登陆成功后，此时可以在浏览器的开发人员工具-网络选项卡搜索如下：`callback?state=`或`pixiv://`，点开它将对应的整段内容复制到前面输出的命令里面并回车，此时会输出相关JSON信息。这时候只需要将名字为`refresh_token`的值复制到后台配置内即可。

<img src="https://github.com/Ishning/astrbot_plugin_parserurl_image/blob/main/4.png?raw=true" width="80%" height="auto" alt="Image"/>
<img width="80%" height="auto" alt="Image" src="https://github.com/Ishning/astrbot_plugin_parserurl_image/blob/main/3.png?raw=true" />
<img width="80%" height="auto" alt="Image" src="https://github.com/Ishning/astrbot_plugin_parserurl_image/blob/main/2.png?raw=true" />

---

## ⚙️ 配置

### Emoji 配置相关

- `parser_emoji_cdn`：有序图片服务地址列表，默认使用 `https://emojicdn.elk.sh` 和 `https://emoji-cdn.mqrio.dev`。仅支持 `{地址}/{emoji字符}?style={样式}` 的地址接口，不支持直接填写 jsDelivr 静态图片目录
- `parser_emoji_style`：首选样式，可选 `facebook`、`apple`、`google`、`twitter`。可选自己喜欢的，支持混合风格

图片请求由 AstrBot 服务器发起。缓存复用插件数据目录的 `cache/emojis/`，跟随全局自动清理。图片全部获取失败时 emoji 留空并保留原宽度；地址列表为空时只使用缓存。B 站专属表情如 `[doge]` 仍按文字显示。

剩余其它请在astrbot的插件配置面板查看并修改

---

## 🎨 效果图

插件默认启用 PIL 实现的通用媒体卡片渲染，效果图如下

<div align="center">

<img src="https://raw.githubusercontent.com/fllesser/nonebot-plugin-parser/refs/heads/resources/resources/renderdamine/video.png" width="160" />
<img src="https://raw.githubusercontent.com/fllesser/nonebot-plugin-parser/refs/heads/resources/resources/renderdamine/9_pic.png" width="160" />
<img src="https://raw.githubusercontent.com/fllesser/nonebot-plugin-parser/refs/heads/resources/resources/renderdamine/4_pic.png" width="160" />
<img src="https://raw.githubusercontent.com/fllesser/nonebot-plugin-parser/refs/heads/resources/resources/renderdamine/repost_video.png" width="160" />
<img src="https://raw.githubusercontent.com/fllesser/nonebot-plugin-parser/refs/heads/resources/resources/renderdamine/repost_2_pic.png" width="160" />

</div>

---

## 🧠 插件工作流程

当插件运行后，每一条消息的处理流程如下：

1. **消息接收**  
   监听所有消息事件，获取消息链与原始文本内容  
   - 支持普通文本、链接、卡片（Json 组件）

2. **基础过滤**  
   - 跳过已被禁用的会话  
   - 跳过空消息  
   - 若消息首段为 `@` 且目标不是本 Bot，则不解析

3. **链接提取与匹配**  
   - 若为卡片消息，先从 Json 中提取 URL  
   - 使用「关键词 + 正则」双重匹配，定位对应解析器  
   - 未匹配到解析规则则直接退出

4. **仲裁判定（Emoji Like Arbiter）**  
   - 仅在 `aiocqhttp` 平台生效  
   - 通过固定表情进行 Bot 间仲裁  
   - 未胜出的 Bot 自动放弃解析

5. **防抖判定（Link Debouncer）**  
   - 对同一会话内的相同链接进行时间窗口限制  
   - 命中防抖规则则跳过解析，避免短时间重复处理

6. **内容解析**  
   - 调用对应平台解析器获取媒体信息  
   - 生成统一的 `ParseResult` 数据结构

7. **媒体下载与消息构建**  
   - 下载视频 / 图片 / 音频 / 文件  
   - 根据配置决定音频发送方式  
   - 可按配置提示下载失败项

8. **卡片渲染（可选）**  
   - 在非简洁模式或无直传媒体时生成媒体卡片  
   - 使用 PIL 渲染并缓存图片

9. **消息合并与发送**  
    - 当消息段数量超过阈值时自动合并为转发消息  
    - 最终将结果发送到对应会话

---

## 🧩 扩展

插件支持自定义解析器，通过继承 `BaseParser` 类并实现 `platform`, `handle` 即可。

示例解析器请看 [示例解析器](https://github.com/Zhalslar/astrbot_plugin_parser/blob/main/core/parsers/example.py)

---

## 🎉 致谢
本项目由[astrbot_plugin_parser](https://github.com/Zhalslar/astrbot_plugin_parser)项目发展而来，原项目[astrbot_plugin_parser](https://github.com/Zhalslar/astrbot_plugin_parser)核心代码来自[nonebot-plugin-parser](https://github.com/fllesser/nonebot-plugin-parser)，喜欢的话请前往原仓库给作者分别点个Star!
