from colorsys import hls_to_rgb
from hashlib import sha256
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .stats import Count, StatsSnapshot

WIDTH = 960
MARGIN = 40
PANEL = "#ffffff"
BACKGROUND = "#eef3f4"
INK = "#172d31"
MUTED = "#486267"
GRID = "#e1ebed"
SUCCESS = "#167a70"
FAILURE = "#ba4b40"


def _platform_colors(platforms: list[str]) -> list[str]:
    known = {"bilibili": "#267bbd", "pixiv": "#a15185"}
    colors = []
    used = set(known.values())
    for platform in platforms:
        color = known.get(platform)
        if color is None:
            hue = int.from_bytes(sha256(platform.encode()).digest()[:2], "big") / 65536
            while True:
                rgb = hls_to_rgb(hue, 0.43, 0.58)
                color = "#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)
                if color not in used:
                    break
                hue = (hue + 0.381966) % 1
        colors.append(color)
        used.add(color)
    return colors


def _count_bars(counts: list[tuple[str, Count]]) -> list[tuple[str, list[int]]]:
    return [(label, [count.success, count.failure]) for label, count in counts]


def _hour_bars(counts: list[Count]) -> list[tuple[str, list[int]]]:
    return _count_bars([(f"{hour:02d}", count) for hour, count in enumerate(counts)])


def _session_rows(
    sessions: dict[str, Count], limit: int, mask_targets: bool
) -> list[tuple[str, int]]:
    ranked = sorted(sessions.items(), key=lambda item: (-item[1].total, item[0]))
    rows = []
    for session, count in ranked[:limit]:
        label = session
        if mask_targets:
            label = f"会话 {sha256(session.encode()).hexdigest()[:10].upper()}"
        rows.append((label, count.total))
    if rest := ranked[limit:]:
        rows.append((f"其他 {len(rest)} 项", sum(count.total for _, count in rest)))
    return rows


def render_stats(
    snapshot: StatsSnapshot,
    platform_names: dict[str, str],
    output: Path,
    font_path: Path,
    *,
    top_targets: int,
    mask_targets: bool,
) -> None:
    """绘制统计卡片，统计数据按调用者选定的会话范围聚合。"""
    global_scope = snapshot.sessions is not None
    targets = _session_rows(snapshot.sessions or {}, top_targets, mask_targets)
    platforms = sorted(
        snapshot.platforms.items(), key=lambda item: (-item[1]["parse"].total, item[0])
    )
    subscriptions = snapshot.subscriptions()
    subscription_platforms = sorted(subscriptions)
    subscription_colors = _platform_colors(subscription_platforms)
    subscription_legend = [platform_names.get(platform, platform) for platform in subscription_platforms]
    legend_height = 25 * ceil(len(subscription_platforms) / 4)
    days = list(snapshot.dates)
    days_per_bar = ceil(len(days) / 31)
    date_buckets = [days[index:index + days_per_bar] for index in range(0, len(days), days_per_bar)]
    date_labels = [bucket[0].strftime("%m-%d") for bucket in date_buckets]
    platform_height = 108 + 48 * max(1, len(platforms))
    subscription_table_height = 108 + 48 * max(1, len(subscriptions))
    target_height = 76 + 48 * max(1, len(targets))
    subscription_top = 942 + platform_height + 17
    subscription_table_top = subscription_top + 186
    subscription_trend_top = subscription_table_top + subscription_table_height + 17
    subscription_chart_top = subscription_trend_top + 237 + legend_height
    target_top = subscription_chart_top + 237 + legend_height
    height = subscription_chart_top + 220 + legend_height + 38
    if global_scope:
        height = target_top + target_height + 38
    image = Image.new("RGB", (WIDTH, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    fonts = {size: ImageFont.truetype(str(font_path), size) for size in (18, 21, 24, 27, 33, 43)}

    def label(x: int | float, y: int, value: str, size: int = 21,
              color: str = INK, anchor: str = "lt") -> None:
        draw.text((x, y), value, fill=color, font=fonts[size], anchor=anchor)

    def panel(top: int, height: int) -> None:
        draw.rounded_rectangle((MARGIN, top, WIDTH - MARGIN, top + height), 8, fill=PANEL)

    def chart(
        top: int, title: str, values: list[tuple[str, list[int]]], label_step: int,
        colors: tuple[str, ...] | list[str] = (SUCCESS, FAILURE),
        legend: list[str] | None = None,
    ) -> None:
        legend_space = 25 * ceil(len(legend) / 4) if legend else 0
        panel(top, 220 + legend_space)
        label(64, top + 22, title, 24)
        if legend:
            for index, (caption, color) in enumerate(zip(legend, colors)):
                x, y = 64 + (index % 4) * 207, top + 56 + (index // 4) * 25
                draw.rectangle((x, y + 3, x + 12, y + 15), fill=color)
                label(x + 20, y, clipped(caption, 178, 18), 18, MUTED)
        maximum = max(1, *(sum(counts) for _, counts in values))
        left, right = 132, 890
        chart_top, baseline = top + 72 + legend_space, top + 173 + legend_space
        for y, tick in ((chart_top, f"{maximum:,}"), (baseline, "0")):
            draw.line((left, y, right, y), fill=GRID, width=2)
            label(left - 10, y, tick, 18, MUTED, "rm")
        step = (right - left) / len(values)
        bar_width = min(44, step * 0.68)
        for index, (caption, counts) in enumerate(values):
            x = left + (index + 0.5) * step
            cumulative = height = 0
            for count, color in zip(counts, colors):
                if not count:
                    continue
                cumulative += count
                scaled = round(cumulative / maximum * (baseline - chart_top))
                upper = min(baseline - chart_top, max(height + 1, scaled))
                if upper > height:
                    draw.rectangle(
                        (x - bar_width / 2, baseline - upper,
                         x + bar_width / 2, baseline - height - 1),
                        fill=color,
                    )
                height = upper
            if index % label_step == 0:
                label(x, baseline + 15, caption, 18, MUTED, "mt")

    def clipped(value: str, width: int, size: int = 21) -> str:
        font = fonts[size]
        if font.getlength(value) <= width:
            return value
        while font.getlength(value + "…") > width:
            value = value[:-1]
        return value + "…"

    since, until = next(iter(snapshot.dates)), next(reversed(snapshot.dates))
    parses = snapshot.totals["parse"]
    downloads = snapshot.totals["download"]
    sends = snapshot.totals["send"]
    peak = snapshot.peak
    label(MARGIN, 36, "全局解析统计" if global_scope else "当前会话解析统计", 43)
    label(MARGIN, 101, f"{since} 至 {until}  ·  {len(snapshot.dates)} 天", 21, MUTED)
    panel(153, 266)
    values = (
        ("解析次数", f"{parses.total:,}"),
        ("解析成功率", parses.rate(parses.success)),
        ("解析失败", f"{parses.failure:,}"),
        ("日均解析", f"{parses.total / len(snapshot.dates):,.1f}"),
        ("峰值", f"{peak[0]:%m-%d} · {peak[1].total:,} 次" if peak else "—"),
        ("媒体下载失败率", f"{downloads.rate(downloads.failure)}  ({downloads.failures()})"),
        ("消息发送失败率", f"{sends.rate(sends.failure)}  ({sends.failures()})"),
    )
    for index, (caption, value) in enumerate(values):
        row, col = (0, index) if index < 4 else (1, index - 4)
        x, y = 64 + col * (216 if row == 0 else 269), 180 + row * 112
        label(x, y, caption, 21, MUTED)
        label(x, y + 40, value, 33 if row == 0 else 21)
    label(333, 371, f"因限制跳过 {downloads.skipped:,} 项", 18, MUTED)
    for x, color, caption in ((739, SUCCESS, "成功"), (829, FAILURE, "失败")):
        draw.rectangle((x, 441, x + 12, 453), fill=color)
        label(x + 20, 437, caption, 18, MUTED)
    trend = _count_bars([
        (caption, Count(
            sum(snapshot.dates[day].success for day in bucket),
            sum(snapshot.dates[day].failure for day in bucket),
        ))
        for caption, bucket in zip(date_labels, date_buckets)
    ])
    bucket_label = f"  ·  每柱 {days_per_bar} 天" if days_per_bar > 1 else ""
    date_label_step = ceil(len(date_buckets) / 10)
    chart(468, f"解析趋势{bucket_label}", trend, date_label_step)
    chart(705, "24 小时分布", _hour_bars(snapshot.hours), 3)

    top = 942
    panel(top, platform_height)
    label(64, top + 20, "平台排行", 27)
    for x, caption in ((395, "解析次数"), (643, "下载失败 / 总尝试"), (891, "发送失败 / 总尝试")):
        label(x, top + 65, caption, 18, MUTED, "rt")
    for index, (platform, metrics) in enumerate(platforms):
        y = top + 106 + 48 * index
        draw.line((64, y - 10, 892, y - 10), fill=GRID)
        label(64, y, clipped(platform_names.get(platform, platform), 200))
        label(395, y, f"{metrics['parse'].total:,}", anchor="rt")
        label(643, y, metrics["download"].failures(), anchor="rt")
        label(891, y, metrics["send"].failures(), anchor="rt")
    if not platforms:
        label(64, top + 106, "暂无记录", color=MUTED)

    fetched = snapshot.totals["subscription"]
    pushed = snapshot.totals["subscription_send"]
    panel(subscription_top, 169)
    label(64, subscription_top + 20, "订阅概览", 27)
    subscription_values = (
        ("订阅获取总次数", f"{fetched.total:,}"),
        ("订阅发送成功率", pushed.rate(pushed.success)),
        ("订阅发送失败数", f"{pushed.failure:,}" if pushed.total else "—"),
        ("日均订阅获取", f"{fetched.total / len(snapshot.dates):,.1f}"),
    )
    for index, (caption, value) in enumerate(subscription_values):
        x = 64 + 216 * index
        label(x, subscription_top + 65, caption, 21, MUTED)
        label(x, subscription_top + 100, value, 24)
    label(280, subscription_top + 136, f"共 {pushed.total:,} 次发送请求", 18, MUTED)

    top = subscription_table_top
    panel(top, subscription_table_height)
    label(64, top + 20, "订阅平台", 27)
    for x, caption in ((395, "获取次数"), (643, "获取成功"), (891, "获取失败")):
        label(x, top + 65, caption, 18, MUTED, "rt")
    for index, (platform, count) in enumerate(subscriptions.items()):
        y = top + 106 + 48 * index
        draw.line((64, y - 10, 892, y - 10), fill=GRID)
        label(64, y, clipped(platform_names.get(platform, platform), 200))
        label(395, y, f"{count.total:,}", anchor="rt")
        label(643, y, f"{count.success:,}", anchor="rt")
        label(891, y, f"{count.failure:,}", anchor="rt")
    if not subscriptions:
        label(64, top + 106, "暂无订阅获取记录", color=MUTED)
    subscription_trend = [
        (caption, [
            sum(snapshot.subscription_dates.get(day, {}).get(platform, 0) for day in bucket)
            for platform in subscription_platforms
        ])
        for caption, bucket in zip(date_labels, date_buckets)
    ]
    chart(
        subscription_trend_top, f"订阅获取趋势{bucket_label}", subscription_trend,
        date_label_step, subscription_colors, subscription_legend,
    )
    chart(
        subscription_chart_top,
        f"今日订阅获取 24 小时分布  ·  {until:%m-%d}",
        [
            (f"{hour:02d}", [counts.get(platform, 0) for platform in subscription_platforms])
            for hour, counts in enumerate(snapshot.subscription_hours)
        ],
        3,
        subscription_colors,
        subscription_legend,
    )
    if global_scope:
        top = target_top
        panel(top, target_height)
        label(64, top + 20, "会话排行", 27)
        for index, (name, count) in enumerate(targets):
            y = top + 73 + 48 * index
            draw.line((64, y - 10, 892, y - 10), fill=GRID)
            label(64, y, clipped(name, 620))
            label(891, y, f"{count:,} 次", anchor="rt")
        if not targets:
            label(64, top + 73, "暂无记录", color=MUTED)

    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG")
