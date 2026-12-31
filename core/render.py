import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import lru_cache, wraps
from io import BytesIO
from itertools import groupby
from pathlib import Path
from typing import ClassVar, ParamSpec, TypeVar

import aiofiles
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from astrbot.api import logger

from .config import PluginConfig
from .data import GraphicsContent, ParseResult
from .emoji import EmojiBudget, EmojiSource, iter_text_units

# 定义类型变量
P = ParamSpec("P")
T = TypeVar("T")

Color = tuple[int, int, int]
PILImage = Image.Image


def suppress_exception(
    func: Callable[P, T],
) -> Callable[P, T | None]:
    """装饰器：捕获所有异常并返回 None"""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> T | None:
        try:
            return func(*args, **kwargs)
        except Exception as e:
            logger.warning(f"函数 {func.__name__} 执行失败: {e}")
            return None

    return wrapper


def suppress_exception_async(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T | None]]:
    """装饰器：捕获所有异常并返回 None"""

    @wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T | None:
        try:
            return await func(*args, **kwargs)
        except Exception as e:
            logger.warning(f"函数 {func.__name__} 执行失败: {e}")
            return None

    return wrapper


@dataclass(eq=False, frozen=True, slots=True)
class FontInfo:
    """字体信息数据类"""

    font: ImageFont.FreeTypeFont
    line_height: int
    cjk_width: int
    faces: tuple[tuple[ImageFont.FreeTypeFont, frozenset[int]], ...] = ()
    baseline: int = 0

    def __hash__(self) -> int:
        """实现哈希方法以支持 @lru_cache"""
        return hash((id(self.font), self.line_height, self.cjk_width))

    @lru_cache(maxsize=400)
    def get_char_width(self, char: str) -> float:
        """获取字符宽度，使用缓存优化"""
        return self.font.getlength(char)

    def get_char_width_fast(self, char: str) -> float:
        """快速获取单个字符宽度"""
        if "\u4e00" <= char <= "\u9fff":
            return self.cjk_width
        else:
            return self.get_char_width(char)

    @lru_cache(maxsize=1024)
    def font_for(self, char: str) -> ImageFont.FreeTypeFont:
        codepoint = ord(char)
        for face, coverage in self.faces:
            if codepoint in coverage:
                return face
        return self.font

    def get_text_width(self, text: str) -> float:
        """计算文本宽度，使用预计算的字符宽度优化性能

        Args:
            text: 要计算宽度的文本

        Returns:
            文本宽度（像素）
        """
        if not text:
            return 0

        total_width = 0
        if self.faces:
            for face, group in groupby(
                iter_text_units(text),
                key=lambda unit: None if unit[1] else self.font_for(unit[0]),
            ):
                if face is None:
                    total_width += sum(self.font.size for _ in group)
                else:
                    total_width += face.getlength("".join(value for value, _ in group))
            return total_width

        for char, is_emoji in iter_text_units(text):
            total_width += (
                self.font.size if is_emoji else self.get_char_width_fast(char)
            )
        return total_width

    def draw_text(
        self,
        draw: ImageDraw.ImageDraw,
        xy: tuple[float, float],
        text: str,
        fill: Color,
        stroke_width: int = 0,
    ) -> float:
        x, y = xy
        if not self.faces:
            draw.text(xy, text, font=self.font, fill=fill, stroke_width=stroke_width)
            return self.get_text_width(text)

        for face, chars in groupby(text, key=self.font_for):
            run = "".join(chars)
            draw.text(
                (x, y + self.baseline), run, font=face, fill=fill,
                anchor="ls", stroke_width=stroke_width,
            )
            x += face.getlength(run)
        return x - xy[0]


@dataclass(eq=False, frozen=True, slots=True)
class FontSet:
    """字体集数据类"""

    _FONT_SIZES = (
        ("name", 28),
        ("title", 30),
        ("large_title", 36),
        ("warning", 38),
        ("text", 24),
        ("extra", 24),
        ("indicator", 60),
    )
    """字体大小"""

    name_font: FontInfo
    title_font: FontInfo
    large_title_font: FontInfo
    warning_font: FontInfo
    text_font: FontInfo
    extra_font: FontInfo
    indicator_font: FontInfo

    @classmethod
    def new(
        cls,
        font_path: Path,
        *,
        primary: Path | None = None,
        fallbacks: tuple[Path, ...] = (),
    ) -> "FontSet":
        primary = primary or font_path
        paths = dict.fromkeys((primary, *fallbacks, font_path))
        sizes = {size for _, size in cls._FONT_SIZES}
        available = {}
        for path in paths:
            try:
                fonts = {size: ImageFont.truetype(path, size) for size in sizes}
                coverage = frozenset()
                if len(paths) > 1:
                    with TTFont(path, lazy=True) as source:
                        coverage = frozenset(
                            codepoint
                            for codepoint, glyph in (source.getBestCmap() or {}).items()
                            if glyph != ".notdef"
                        )
                    if not coverage:
                        raise ValueError("字体没有可用的 Unicode 字形")
                available[path] = (fonts, coverage)
            except Exception as exc:
                if path == font_path:
                    raise
                logger.warning(f"跳过无法加载的卡片字体「{path.name}」: {exc}")

        if primary not in available:
            primary = font_path
        ordered = [primary, *(path for path in available if path != primary)]
        font_infos: dict[str, FontInfo] = {}
        for name, size in cls._FONT_SIZES:
            font = available[primary][0][size]
            faces = ()
            if len(ordered) > 1:
                faces = tuple(
                    (available[path][0][size], available[path][1]) for path in ordered
                )
            baseline, descent = font.getmetrics()
            if faces:
                metrics = [face.getmetrics() for face, _ in faces]
                baseline = max(ascent for ascent, _ in metrics)
                descent = max(value for _, value in metrics)
            font_infos[f"{name}_font"] = FontInfo(
                font=font,
                line_height=baseline + descent,
                cjk_width=size,
                faces=faces,
                baseline=baseline,
            )
        return FontSet(**font_infos)


@dataclass(eq=False, frozen=True, slots=True)
class SectionData:
    """基础部分数据类"""

    height: int


@dataclass(eq=False, frozen=True, slots=True)
class HeaderSectionData(SectionData):
    """Header 部分数据"""

    avatar: PILImage | None
    name_lines: list[str]
    time_lines: list[str]
    text_height: int


@dataclass(eq=False, frozen=True, slots=True)
class TitleSectionData(SectionData):
    """标题部分数据"""

    lines: list[str]
    font: FontInfo | None = None


@dataclass(eq=False, frozen=True, slots=True)
class CoverSectionData(SectionData):
    """封面部分数据"""

    cover_img: PILImage


@dataclass(eq=False, frozen=True, slots=True)
class TextSectionData(SectionData):
    """文本部分数据"""

    lines: list[str]


@dataclass(eq=False, frozen=True, slots=True)
class WarningSectionData(SectionData):
    """强调提示部分数据"""

    lines: list[str]


@dataclass(eq=False, frozen=True, slots=True)
class ExtraSectionData(SectionData):
    """额外信息部分数据"""

    lines: list[str]
    bold_lines: list[str] = field(default_factory=list)


@dataclass(eq=False, frozen=True, slots=True)
class RepostSectionData(SectionData):
    """转发部分数据"""

    scaled_image: PILImage


@dataclass(eq=False, frozen=True, slots=True)
class ImageGridSectionData(SectionData):
    """图片网格部分数据"""

    images: list[PILImage]
    cols: int
    rows: int
    has_more: bool
    remaining_count: int


@dataclass(eq=False, frozen=True, slots=True)
class GraphicsSectionData(SectionData):
    """图文内容部分数据"""

    text_lines: list[str]
    image: PILImage
    alt_text: str | None = None


@dataclass
class RenderContext:
    """渲染上下文，存储渲染过程中的状态信息"""

    result: ParseResult
    """解析结果"""
    card_width: int
    """卡片宽度"""
    content_width: int
    """内容宽度"""
    image: PILImage
    """当前图像"""
    draw: ImageDraw.ImageDraw
    """绘图对象"""
    not_repost: bool = True
    """是否为非转发内容"""
    y_pos: int = 0
    """当前绘制位置（绘制阶段使用）"""
    emoji_budget: EmojiBudget = field(default_factory=EmojiBudget)
    """当前卡片（包括转发）的 emoji 获取预算"""


class Renderer:
    """统一的渲染器，将解析结果转换为消息"""

    # 卡片配置常量
    PADDING = 25
    """内边距"""
    AVATAR_SIZE = 80
    """头像大小"""
    AVATAR_TEXT_GAP = 15
    """头像和文字之间的间距"""
    MAX_COVER_WIDTH = 1000
    """封面最大宽度"""
    MAX_COVER_HEIGHT = 800
    """封面最大高度"""
    DEFAULT_CARD_WIDTH = 800
    """默认卡片宽度"""
    MIN_CARD_WIDTH = 400
    """最小卡片宽度"""
    SECTION_SPACING = 15
    """部分间距"""
    NAME_TIME_GAP = 5
    """名称和时间之间的间距"""
    AVATAR_UPSCALE_FACTOR = 2
    """头像圆形框超采样倍数"""

    # 图片处理配置
    MIN_COVER_WIDTH = 300
    """最小封面宽度"""
    MIN_COVER_HEIGHT = 200
    """最小封面高度"""
    MAX_IMAGE_HEIGHT = 800
    """图片最大高度限制"""
    IMAGE_3_GRID_SIZE = 300
    """图片3列网格最大尺寸"""
    IMAGE_2_GRID_SIZE = 400
    """图片2列网格最大尺寸"""
    IMAGE_GRID_SPACING = 4
    """图片网格间距"""
    MAX_IMAGES_DISPLAY = 9
    """最大显示图片数量"""
    IMAGE_GRID_COLS = 3
    """图片网格列数"""

    # 转发内容配置
    REPOST_PADDING = 12
    """转发内容内边距"""
    REPOST_SCALE = 0.88
    """转发缩放比例"""

    # 颜色配置
    BG_COLOR: ClassVar[Color] = (255, 255, 255)
    """背景色"""
    TEXT_COLOR: ClassVar[Color] = (51, 51, 51)
    """文本色"""
    HEADER_COLOR: ClassVar[Color] = (0, 122, 255)
    """标题色"""
    EXTRA_COLOR: ClassVar[Color] = (136, 136, 136)
    WARNING_COLOR: ClassVar[Color] = (210, 35, 35)
    """额外信息色"""
    REPOST_BG_COLOR: ClassVar[Color] = (247, 247, 247)
    """转发背景色"""
    REPOST_BORDER_COLOR: ClassVar[Color] = (230, 230, 230)
    """转发边框色"""

    # 资源名称
    _RESOURCES = "resources"
    _LOGOS = "logos"
    _BUTTON_FILENAME = "media_button.png"
    _FONT_FILENAME = "HYSongYunLangHeiW-1.ttf"

    # 路径配置
    RESOURCES_DIR: ClassVar[Path] = Path(__file__).parent / _RESOURCES
    """资源目录"""
    LOGOS_DIR: ClassVar[Path] = RESOURCES_DIR / _LOGOS
    """各平台LOGO目录"""
    DEFAULT_FONT_PATH: ClassVar[Path] = RESOURCES_DIR / _FONT_FILENAME
    """默认字体路径"""
    DEFAULT_VIDEO_BUTTON_PATH: ClassVar[Path] = RESOURCES_DIR / _BUTTON_FILENAME
    """默认视频按钮路径"""

    def __init__(self, config: PluginConfig):
        self.cfg = config
        self.EMOJI_SOURCE = EmojiSource(config)

    @classmethod
    def load_resources(cls):
        """加载资源"""
        cls._load_fonts()
        cls._load_video_button()
        cls._load_platform_logos()

    def load_configured_resources(self) -> None:
        self.load_resources()
        root = self.cfg.data_dir.resolve()
        paths: dict[str, Path] = {}
        for entry in dict.fromkeys(
            (*self.cfg.preferred_font_files, *self.cfg.fallback_font_files)
        ):
            try:
                path = (root / entry).resolve()
            except (OSError, RuntimeError, ValueError):
                logger.warning(f"跳过无法解析的卡片字体路径「{Path(entry).name}」")
                continue
            if (
                not path.is_relative_to(root)
                or path.suffix.lower() not in {".ttf", ".otf"}
            ):
                logger.warning(f"跳过无效的卡片字体路径「{Path(entry).name}」")
                continue
            paths[entry] = path

        preferred = self.cfg.preferred_font_files
        primary = paths.get(preferred[0]) if preferred else None
        if paths:
            self.fontset = FontSet.new(
                self.DEFAULT_FONT_PATH, primary=primary, fallbacks=tuple(paths.values())
            )
        else:
            self.fontset = type(self).fontset

    @classmethod
    def _load_fonts(cls):
        """预加载自定义字体"""
        font_path = cls.DEFAULT_FONT_PATH
        # 创建 FontSet 对象
        cls.fontset = FontSet.new(font_path)
        logger.info(f"加载字体「{font_path.name}」成功")

    @classmethod
    def _load_video_button(cls):
        """预加载视频按钮"""
        with Image.open(cls.DEFAULT_VIDEO_BUTTON_PATH) as img:
            cls.video_button_image: PILImage = img.convert("RGBA")
        # 获取alpha 通道，设置透明度为 30%
        alpha = cls.video_button_image.split()[-1]
        alpha = alpha.point(lambda x: int(x * 0.3))
        cls.video_button_image.putalpha(alpha)

    @classmethod
    def _load_platform_logos(cls) -> None:
        cls.platform_logos = {}
        for p in cls.LOGOS_DIR.rglob("*.png"):
            try:
                with Image.open(p) as img:
                    cls.platform_logos[p.stem] = img.convert("RGBA")
            except Exception:
                continue

    async def text(
        self,
        ctx: RenderContext,
        xy: tuple[float, float],
        lines: list[str],
        font: FontInfo,
        fill: Color,
        *,
        stroke_width: int = 0,
    ) -> int:
        """绘制文本；emoji 获取失败时只保留排版宽度。"""
        units = [list(iter_text_units(line)) for line in lines]
        emojis = {value for line in units for value, is_emoji in line if is_emoji}
        images = await self.EMOJI_SOURCE.fetch_images(emojis, ctx.emoji_budget)
        await asyncio.to_thread(
            self._draw_text_lines, ctx.image, xy, units, font, fill, images, stroke_width
        )
        return font.line_height * len(lines)

    @staticmethod
    def _draw_text_lines(
        image: PILImage,
        xy: tuple[float, float],
        lines: list[list[tuple[str, bool]]],
        font: FontInfo,
        fill: Color,
        emojis: dict[str, PILImage | None],
        stroke_width: int = 0,
    ) -> None:
        draw = ImageDraw.Draw(image)
        x, y = xy
        size = font.font.size
        y_offset = (font.line_height - size) // 2
        resized: dict[str, PILImage] = {}
        for line in lines:
            current_x = x
            for is_emoji, group in groupby(line, key=lambda unit: unit[1]):
                if not is_emoji:
                    text = "".join(value for value, _ in group)
                    current_x += font.draw_text(
                        draw, (current_x, y), text, fill, stroke_width
                    )
                    continue
                for value, _ in group:
                    if emoji_image := emojis.get(value):
                        if value not in resized:
                            width = max(1, size - 2)
                            height = max(
                                1, round(width * emoji_image.height / emoji_image.width)
                            )
                            resized[value] = emoji_image.resize(
                                (width, height), Image.Resampling.LANCZOS
                            )
                        glyph = resized[value]
                        image.paste(
                            glyph, (round(current_x + 1), round(y + y_offset)), glyph
                        )
                    current_x += size
            y += font.line_height

    async def _create_card_image(
        self,
        result: ParseResult,
        not_repost: bool = True,
        emoji_budget: EmojiBudget | None = None,
    ) -> PILImage:
        """创建卡片图片（用于递归调用）

        Args:
            result: 解析结果
            not_repost: 是否为非转发内容，转发内容为 False
            emoji_budget: 与转发卡片共用的 emoji 获取预算

        Returns:
            PIL Image 对象
        """
        # 计算必要参数
        card_width = self.DEFAULT_CARD_WIDTH
        content_width = card_width - 2 * self.PADDING

        # 计算各部分内容的高度
        emoji_budget = emoji_budget or EmojiBudget()
        sections = await self._calculate_sections(result, content_width, emoji_budget)

        # 计算总高度
        card_height = sum(section.height for section in sections)
        card_height += self.PADDING * 2 + self.SECTION_SPACING * (len(sections) - 1)

        # 把创建画布这种分配内存的操作放入线程池，以防极高分辨率下的卡顿
        bg_color = self.BG_COLOR if not_repost else self.REPOST_BG_COLOR
        image = await asyncio.to_thread(
            Image.new, "RGB", (card_width, card_height), bg_color
        )

        # 创建完整的渲染上下文
        ctx = RenderContext(
            result=result,
            card_width=card_width,
            content_width=content_width,
            image=image,
            draw=ImageDraw.Draw(image),
            not_repost=not_repost,
            y_pos=self.PADDING,  # 以 padding 作为起始
            emoji_budget=emoji_budget,
        )
        # 绘制各部分内容
        await self._draw_sections(ctx, sections)
        return image

    async def render_card(self, result: ParseResult) -> Path | None:
        """渲染卡片并落盘，失败返回 None"""
        cache = self.cfg.cache_dir / f"card_{uuid.uuid4().hex}.png"
        try:
            img = await self._create_card_image(result)
            buf = BytesIO()
            await asyncio.to_thread(img.save, buf, format="PNG")

            async with aiofiles.open(cache, "wb") as fp:
                await fp.write(buf.getvalue())
            return cache
        except Exception:
            logger.error(
                f"Failed to render card for result={result}",
            )
            return None

    #按上架需求进行核心分离，将高频 CPU/IO 任务拆解，以下为同步#
    def _sync_load_and_resize_cover(
        self,
        cover_path: Path | None,
        content_width: int,
    ) -> PILImage | None:
        """CPU/IO 操作：在子线程中加载并调整封面尺寸"""
        """加载并调整封面尺寸

        Args:
            cover_path: 封面路径
            content_width: 内容区域宽度, 封面会缩放到此宽度以确保左右padding一致
        """
        if not cover_path or not cover_path.exists():
            return None

        with Image.open(cover_path) as original_img:
            # 转换为 RGB 模式以确保兼容性
            if original_img.mode not in ("RGB", "RGBA"):
                cover_img = original_img.convert("RGB")
            else:
                cover_img = original_img

            # 封面宽度应该等于内容区域宽度，以确保左右padding一致
            target_width = content_width

            # 计算缩放比例（保持宽高比）
            if cover_img.width != target_width:
                scale_ratio = target_width / cover_img.width
                new_width = target_width
                new_height = int(cover_img.height * scale_ratio)

                # 检查高度是否超过最大限制
                if new_height > self.MAX_COVER_HEIGHT:
                    # 如果高度超限，按高度重新计算
                    scale_ratio = self.MAX_COVER_HEIGHT / new_height
                    new_height = self.MAX_COVER_HEIGHT
                    new_width = int(new_width * scale_ratio)

                cover_img = cover_img.resize(
                    (new_width, new_height),
                    Image.Resampling.LANCZOS,
                )
            elif cover_img is original_img:
                # 如果没有做任何转换，需要 copy 一份，因为原图会在 with 结束时关闭
                cover_img = cover_img.copy()

            return cover_img

    def _sync_load_and_process_avatar(self, avatar: Path | None) -> PILImage | None:
        """CPU/IO 操作：在子线程中加载并处理头像（圆形裁剪，带抗锯齿"""
        """加载并处理头像（圆形裁剪，带抗锯齿）"""
        if not avatar or not avatar.exists():
            return None

        with Image.open(avatar) as original_img:
            # 转换为 RGBA 模式（用于更好的抗锯齿效果）
            if original_img.mode != "RGBA":
                avatar_img = original_img.convert("RGBA")
            else:
                avatar_img = original_img

            # 使用超采样技术提高质量：先放大到指定倍数
            scale = self.AVATAR_UPSCALE_FACTOR
            temp_size = self.AVATAR_SIZE * scale
            avatar_img = avatar_img.resize(
                (temp_size, temp_size),
                Image.Resampling.LANCZOS,
            )

            # 创建高分辨率圆形遮罩（带抗锯齿）
            mask = Image.new("L", (temp_size, temp_size), 0)
            mask_draw = ImageDraw.Draw(mask)
            mask_draw.ellipse((0, 0, temp_size - 1, temp_size - 1), fill=255)

            # 应用遮罩
            output_avatar = Image.new(
                "RGBA",
                (temp_size, temp_size),
                (0, 0, 0, 0),
            )
            output_avatar.paste(avatar_img, (0, 0))
            output_avatar.putalpha(mask)

            # 缩小到目标尺寸（抗锯齿缩放）
            output_avatar = output_avatar.resize(
                (self.AVATAR_SIZE, self.AVATAR_SIZE),
                Image.Resampling.LANCZOS,
            )
            return output_avatar

    def _sync_process_graphics_image(
        self, img_path: Path, content_width: int
    ) -> PILImage:
        """CPU/IO 操作：在子线程处理长图/配图等待"""
        with Image.open(img_path) as original_img:
            if original_img.mode not in ("RGB", "RGBA"):
                original_img = original_img.convert("RGB")
            # 调整图片尺寸以适应内容宽度
            if original_img.width > content_width:
                ratio = content_width / original_img.width
                new_height = int(original_img.height * ratio)
                image = original_img.resize(
                    (content_width, new_height),
                    Image.Resampling.LANCZOS,
                )
            else:
                image = original_img.copy()
            return image

    def _sync_load_and_process_grid_image(
        self,
        img_path: Path,
        content_width: int,
        img_count: int,
    ) -> PILImage | None:
        """CPU/IO 操作：在子线程加载并处理网格切图"""
        if not img_path.exists():
            return None

        with Image.open(img_path) as original_img:
            if original_img.mode not in ("RGB", "RGBA"):
                img = original_img.convert("RGB")
            else:
                img = original_img

            if img_count >= 2:
                img = self._crop_to_square(img)

            if img_count == 1:
                max_width = content_width
                max_height = min(self.MAX_IMAGE_HEIGHT, content_width)
                if img.width > max_width or img.height > max_height:
                    ratio = min(max_width / img.width, max_height / img.height)
                    new_size = (int(img.width * ratio), int(img.height * ratio))
                    img = img.resize(new_size, Image.Resampling.LANCZOS)
                elif img is original_img:
                    img = img.copy()
            else:
                if img_count in (2, 4):
                    num_gaps = 3
                    max_size = (content_width - self.IMAGE_GRID_SPACING * num_gaps) // 2
                    max_size = min(max_size, self.IMAGE_2_GRID_SIZE)
                else:
                    num_gaps = self.IMAGE_GRID_COLS + 1
                    max_size = (
                        content_width - self.IMAGE_GRID_SPACING * num_gaps
                    ) // self.IMAGE_GRID_COLS
                    max_size = min(max_size, self.IMAGE_3_GRID_SIZE)

                if img.width > max_size or img.height > max_size:
                    ratio = min(max_size / img.width, max_size / img.height)
                    new_size = (int(img.width * ratio), int(img.height * ratio))
                    img = img.resize(new_size, Image.Resampling.LANCZOS)
                elif img is original_img:
                    img = img.copy()

            return img

    #异步封装入口---#
    @suppress_exception_async
    async def _load_and_resize_cover(
        self,
        cover_path: Path | None,
        content_width: int,
    ) -> PILImage | None:
        return await asyncio.to_thread(self._sync_load_and_resize_cover, cover_path, content_width)

    @suppress_exception_async
    async def _load_and_process_avatar(self, avatar: Path | None) -> PILImage | None:
        return await asyncio.to_thread(self._sync_load_and_process_avatar, avatar)

    @suppress_exception_async
    async def _load_and_process_grid_image(
        self,
        img_path: Path,
        content_width: int,
        img_count: int,
    ) -> PILImage | None:
        return await asyncio.to_thread(self._sync_load_and_process_grid_image, img_path, content_width, img_count)

    async def _calculate_sections(
        self,
        result: ParseResult,
        content_width: int,
        emoji_budget: EmojiBudget | None = None,
    ) -> list[SectionData]:
        """计算各部分内容的高度和数据"""
        sections: list[SectionData] = []
        bangumi_layout = result.extra.get("layout") == "bangumi"

        # 1. Header 部分
        header_section = await self._calculate_header_section(result, content_width)
        if header_section is not None:
            sections.append(header_section)

        # 2. 标题部分
        title_section = None
        if result.title:
            title_font = (
                self.fontset.large_title_font
                if bangumi_layout else self.fontset.title_font
            )
            title_lines = self._wrap_text(
                result.title,
                content_width,
                title_font,
            )
            title_height = len(title_lines) * title_font.line_height
            title_section = TitleSectionData(
                height=title_height, lines=title_lines, font=title_font
            )
            if not bangumi_layout:
                sections.append(title_section)

        # 3. 封面，图集，图文内容
        cover_p_resolved: Path | None = None
        try:
            _cover = result.cover_path
            if _cover is not None:
                if hasattr(_cover, "__await__"):
                    _awaited_cover = await _cover  # type: ignore
                    if isinstance(_awaited_cover, Path):
                        cover_p_resolved = _awaited_cover
                elif isinstance(_cover, Path):
                    cover_p_resolved = _cover
        except Exception as e:
            logger.warning(f"获取封面异常，按无封面处理: {e}")

        # 原此处方法已转为异步调用
        if cover_img := await self._load_and_resize_cover(
            cover_p_resolved,
            content_width=content_width,
        ):
            sections.append(
                CoverSectionData(height=cover_img.height, cover_img=cover_img)
            )
        elif result.img_contents:
            # 如果没有封面但有图片，处理图片列表
            img_grid_section = await self._calculate_image_grid_section(
                result,
                content_width,
            )
            if img_grid_section:
                sections.append(img_grid_section)
        elif result.graphics_contents:
            for graphics_content in result.graphics_contents:
                graphics_section = await self._calculate_graphics_section(
                    graphics_content,
                    content_width,
                )
                if graphics_section:
                    sections.append(graphics_section)

        if bangumi_layout and title_section is not None:
            sections.append(title_section)

        # 5. 强调提示（位于正文之前）
        if warning := result.extra.get("warning"):
            warning_lines = self._wrap_text(
                str(warning), content_width, self.fontset.warning_font
            )
            warning_height = len(warning_lines) * self.fontset.warning_font.line_height
            sections.append(WarningSectionData(height=warning_height, lines=warning_lines))

        # 6. 文本内容
        if result.text:
            text_lines = self._wrap_text(
                result.text,
                content_width,
                self.fontset.text_font,
            )
            text_height = len(text_lines) * self.fontset.text_font.line_height
            sections.append(TextSectionData(height=text_height, lines=text_lines))

        # 7. 额外信息
        bold_info = result.extra.get("bold_info")
        if result.extra_info or bold_info:
            extra_lines = self._wrap_text(
                result.extra_info,
                content_width,
                self.fontset.extra_font,
            )
            bold_lines = self._wrap_text(
                bold_info, content_width, self.fontset.extra_font,
            )
            extra_height = (
                len(extra_lines) + len(bold_lines)
            ) * self.fontset.extra_font.line_height
            sections.append(
                ExtraSectionData(height=extra_height, lines=extra_lines, bold_lines=bold_lines)
            )

        # 7. 转发内容
        if result.repost:
            repost_section = await self._calculate_repost_section(
                result.repost, emoji_budget
            )
            if repost_section:
                sections.append(repost_section)

        return sections

    @suppress_exception_async
    async def _calculate_graphics_section(
        self, graphics_content: GraphicsContent, content_width: int
    ) -> GraphicsSectionData | None:
        """计算图文内容部分的高度和内容"""
        # 加载图片
        img_path = await graphics_content.get_path()

        # 修改了原方法，将耗时的图片操作通过子线程完成
        image = await asyncio.to_thread(self._sync_process_graphics_image, img_path, content_width)

        # 处理文本内容
        text_lines = []
        if graphics_content.text:
            text_lines = self._wrap_text(
                graphics_content.text,
                content_width,
                self.fontset.text_font,
            )

        # 计算总高度：文本高度 + 图片高度 + alt文本高度 + 间距
        text_height = (
            len(text_lines) * self.fontset.text_font.line_height
            if text_lines
            else 0
        )
        alt_height = (
            self.fontset.extra_font.line_height if graphics_content.alt else 0
        )
        total_height = text_height + image.height + alt_height
        if text_lines:
            total_height += self.SECTION_SPACING  # 文本和图片之间的间距
        if graphics_content.alt:
            total_height += self.SECTION_SPACING  # 图片和alt文本之间的间距

        return GraphicsSectionData(
            height=total_height,
            text_lines=text_lines,
            image=image,
            alt_text=graphics_content.alt,
        )

    @suppress_exception_async
    async def _calculate_header_section(
        self,
        result: ParseResult,
        content_width: int,
    ) -> HeaderSectionData | None:
        """计算 header 部分的高度和内容"""
        if result.author is None:
            return None

        # 修改了原方法，现在头像的处理是完全非阻塞的异步过程
        avatar_path = await result.author.get_avatar_path()
        avatar_img = await self._load_and_process_avatar(avatar_path)

        # 计算文字区域宽度（始终预留头像空间）
        text_area_width = content_width - (self.AVATAR_SIZE + self.AVATAR_TEXT_GAP)

        # 发布者名称
        name_lines = self._wrap_text(
            result.author.name,
            text_area_width,
            self.fontset.name_font,
        )

        # 时间
        time_text = result.formatted_datetime()
        time_lines = self._wrap_text(
            time_text,
            text_area_width,
            self.fontset.extra_font,
        )

        # 计算 header 高度（取头像和文字中较大者）
        text_height = len(name_lines) * self.fontset.name_font.line_height
        if time_lines:
            text_height += (
                self.NAME_TIME_GAP
                + len(time_lines) * self.fontset.extra_font.line_height
            )
        header_height = max(self.AVATAR_SIZE, text_height)

        return HeaderSectionData(
            height=header_height,
            avatar=avatar_img,
            name_lines=name_lines,
            time_lines=time_lines,
            text_height=text_height,
        )

    async def _calculate_repost_section(
        self, repost: ParseResult, emoji_budget: EmojiBudget | None = None
    ) -> RepostSectionData:
        """计算转发内容的高度和内容（递归调用绘制方法）"""
        repost_image = await self._create_card_image(repost, False, emoji_budget)
        # 缩放图片
        scaled_width = int(repost_image.width * self.REPOST_SCALE)
        scaled_height = int(repost_image.height * self.REPOST_SCALE)

        # 修改原方法，现在缩放图片通过子线程实现，避免处理大图片时候的处理阻塞
        repost_image_scaled = await asyncio.to_thread(
            repost_image.resize,
            (scaled_width, scaled_height),
            Image.Resampling.LANCZOS,
        )

        return RepostSectionData(
            height=scaled_height + self.REPOST_PADDING * 2,  # 加上转发容器的内边距
            scaled_image=repost_image_scaled,
        )

    async def _calculate_image_grid_section(
        self, result: ParseResult, content_width: int
    ) -> ImageGridSectionData | None:
        """计算图片网格部分的高度和内容"""
        if not result.img_contents:
            return None

        total_images = len(result.img_contents)
        has_more = total_images > self.MAX_IMAGES_DISPLAY

        if has_more:
            img_contents = result.img_contents[: self.MAX_IMAGES_DISPLAY]
            remaining_count = total_images - self.MAX_IMAGES_DISPLAY
        else:
            img_contents = result.img_contents[: self.MAX_IMAGES_DISPLAY]
            remaining_count = 0

        processed_images = []
        img_count = len(img_contents)

        for img_content in img_contents:
            # 增加 try...except 让在多图时候某一图下载失败时就跳过，而不是避免整个崩溃让渲染中断
            try:
                img_path = await img_content.get_path()
            except Exception as e:
                logger.warning(f"获取网格图片失败，跳过该图: {e}")
                continue

            img = await self._load_and_process_grid_image(
                img_path, content_width, img_count
            )
            if img is not None:
                processed_images.append(img)

        if not processed_images:
            return None

        # 动态更新成功处理的图片数量
        image_count = len(processed_images)

        # 计算网格布局
        if image_count == 1:
            cols, rows = 1, 1
        elif image_count in (2, 4):
            cols, rows = 2, (image_count + 1) // 2
        else:
            cols = self.IMAGE_GRID_COLS
            rows = (image_count + cols - 1) // cols

        # 计算高度
        max_img_height = max(img.height for img in processed_images)
        if len(processed_images) == 1:
            grid_height = max_img_height
        else:
            grid_height = self.IMAGE_GRID_SPACING + rows * (
                max_img_height + self.IMAGE_GRID_SPACING
            )

        return ImageGridSectionData(
            height=grid_height,
            images=processed_images,
            cols=cols,
            rows=rows,
            has_more=has_more,
            remaining_count=remaining_count,
        )

    # 原纯同步的辅助逻辑 -#
    def _crop_to_square(self, img: PILImage) -> PILImage:
        """将图片裁剪为方形（上下切割）"""
        width, height = img.size

        if width == height:
            return img

        if width > height:
            # 宽图片，左右切割
            left = (width - height) // 2
            right = left + height
            return img.crop((left, 0, right, height))
        else:
            # 高图片，上下切割
            top = (height - width) // 2
            bottom = top + width
            return img.crop((0, top, width, bottom))

    async def _draw_sections(
        self, ctx: RenderContext, sections: list[SectionData]
    ) -> None:
        """绘制所有内容到画布上"""
        for section in sections:
            match section:
                case HeaderSectionData() as header:
                    await self._draw_header(ctx, header)
                case TitleSectionData() as title:
                    await self._draw_title(ctx, title.lines, title.font)
                case CoverSectionData() as cover:
                    self._draw_cover(ctx, cover.cover_img)
                case WarningSectionData() as warning:
                    await self._draw_warning(ctx, warning.lines)
                case TextSectionData() as text:
                    await self._draw_text(ctx, text.lines)
                case GraphicsSectionData() as graphics:
                    await self._draw_graphics(ctx, graphics)
                case ExtraSectionData() as extra:
                    await self._draw_extra(ctx, extra)
                case RepostSectionData() as repost:
                    self._draw_repost(ctx, repost)
                case ImageGridSectionData() as image_grid:
                    self._draw_image_grid(ctx, image_grid)

    def _create_avatar_placeholder(self) -> PILImage:
        """创建默认头像占位符"""
        # 头像占位符配置常量
        placeholder_bg_color = (230, 230, 230, 255)
        placeholder_fg_color = (200, 200, 200, 255)
        head_ratio = 0.35  # 头部位置比例
        head_radius_ratio = 1 / 6  # 头部半径比例
        shoulder_y_ratio = 0.55  # 肩部 Y 位置比例
        shoulder_width_ratio = 0.55  # 肩部宽度比例
        shoulder_height_ratio = 0.6  # 肩部高度比例

        placeholder = Image.new(
            "RGBA",
            (self.AVATAR_SIZE, self.AVATAR_SIZE),
            (0, 0, 0, 0),
        )
        draw = ImageDraw.Draw(placeholder)

        # 绘制圆形背景
        draw.ellipse(
            (0, 0, self.AVATAR_SIZE - 1, self.AVATAR_SIZE - 1),
            fill=placeholder_bg_color,
        )

        # 绘制简单的用户图标（圆形头部 + 肩部）
        center_x = self.AVATAR_SIZE // 2
        # 头部圆形
        head_radius = int(self.AVATAR_SIZE * head_radius_ratio)
        head_y = int(self.AVATAR_SIZE * head_ratio)
        draw.ellipse(
            (
                center_x - head_radius,
                head_y - head_radius,
                center_x + head_radius,
                head_y + head_radius,
            ),
            fill=placeholder_fg_color,
        )

        # 肩部
        shoulder_y = int(self.AVATAR_SIZE * shoulder_y_ratio)
        shoulder_width = int(self.AVATAR_SIZE * shoulder_width_ratio)
        shoulder_height = int(self.AVATAR_SIZE * shoulder_height_ratio)
        draw.ellipse(
            (
                center_x - shoulder_width // 2,
                shoulder_y,
                center_x + shoulder_width // 2,
                shoulder_y + shoulder_height,
            ),
            fill=placeholder_fg_color,
        )

        # 创建圆形遮罩确保不超出边界
        mask = Image.new("L", (self.AVATAR_SIZE, self.AVATAR_SIZE), 0)
        mask_draw = ImageDraw.Draw(mask)
        mask_draw.ellipse((0, 0, self.AVATAR_SIZE - 1, self.AVATAR_SIZE - 1), fill=255)

        # 应用遮罩
        placeholder.putalpha(mask)
        return placeholder

    async def _draw_header(
        self, ctx: RenderContext, section: HeaderSectionData
    ) -> None:
        """绘制 header 部分"""
        x_pos = self.PADDING

        # 绘制头像或占位符，这里也可以使用异步操作。不过这是极低频微小开销可以不管
        avatar = section.avatar if section.avatar else await asyncio.to_thread(self._create_avatar_placeholder)
        ctx.image.paste(avatar, (x_pos, ctx.y_pos), avatar)

        # 文字始终从头像位置后面开始
        text_x = self.PADDING + self.AVATAR_SIZE + self.AVATAR_TEXT_GAP

        # 计算文字垂直居中位置（对齐头像中轴）
        avatar_center = ctx.y_pos + self.AVATAR_SIZE // 2
        text_start_y = avatar_center - section.text_height // 2
        text_y = text_start_y

        # 发布者名称（蓝色）
        text_y += await self.text(
            ctx,
            (text_x, text_y),
            section.name_lines,
            self.fontset.name_font,
            fill=self.HEADER_COLOR,
        )

        # 时间（灰色）
        if section.time_lines:
            text_y += self.NAME_TIME_GAP
            text_y += await self.text(
                ctx,
                (text_x, text_y),
                section.time_lines,
                self.fontset.extra_font,
                fill=self.EXTRA_COLOR,
            )

        # 在右侧绘制平台 logo（仅在非转发内容时绘制）
        if ctx.not_repost:
            platform_name = ctx.result.platform.name
            if platform_name in self.platform_logos:
                logo_img = self.platform_logos[platform_name]
                # 计算 logo 位置（右侧对齐）
                logo_x = ctx.image.width - self.PADDING - logo_img.width
                # 垂直居中对齐头像
                logo_y = ctx.y_pos + (self.AVATAR_SIZE - logo_img.height) // 2
                ctx.image.paste(logo_img, (logo_x, logo_y), logo_img)

        ctx.y_pos += section.height + self.SECTION_SPACING

    async def _draw_title(
        self, ctx: RenderContext, lines: list[str], font: FontInfo | None = None
    ) -> None:
        """绘制标题"""
        ctx.y_pos += await self.text(
            ctx,
            (self.PADDING, ctx.y_pos),
            lines,
            font or self.fontset.title_font,
            self.TEXT_COLOR,
        )

        ctx.y_pos += self.SECTION_SPACING

    def _draw_cover(self, ctx: RenderContext, cover_img: PILImage) -> None:
        """绘制封面"""
        # 封面从左边padding开始，和文字、头像对齐
        x_pos = self.PADDING
        ctx.image.paste(cover_img, (x_pos, ctx.y_pos))

        # 添加视频播放按钮（居中）
        button_size = 128  # 固定使用 128x128 尺寸
        button_x = x_pos + (cover_img.width - button_size) // 2
        button_y = ctx.y_pos + (cover_img.height - button_size) // 2
        ctx.image.paste(
            self.video_button_image,
            (button_x, button_y),
            self.video_button_image,
        )

        ctx.y_pos += cover_img.height + self.SECTION_SPACING

    async def _draw_text(self, ctx: RenderContext, lines: list[str]) -> None:
        """绘制文本内容"""
        ctx.y_pos += await self.text(
            ctx,
            (self.PADDING, ctx.y_pos),
            lines,
            self.fontset.text_font,
            fill=self.TEXT_COLOR,
        )
        ctx.y_pos += self.SECTION_SPACING

    async def _draw_warning(self, ctx: RenderContext, lines: list[str]) -> None:
        """以标题字号绘制强调提示。"""
        ctx.y_pos += await self.text(
            ctx,
            (self.PADDING, ctx.y_pos),
            lines,
            self.fontset.warning_font,
            fill=self.WARNING_COLOR,
        )
        ctx.y_pos += self.SECTION_SPACING

    async def _draw_graphics(
        self, ctx: RenderContext, section: GraphicsSectionData
    ) -> None:
        """绘制图文内容"""
        # 绘制文本内容（如果有）
        if section.text_lines:
            ctx.y_pos += await self.text(
                ctx,
                (self.PADDING, ctx.y_pos),
                section.text_lines,
                self.fontset.text_font,
                fill=self.TEXT_COLOR,
            )
            ctx.y_pos += self.SECTION_SPACING  # 文本和图片之间的间距

        # 绘制图片（居中）
        x_pos = self.PADDING + (ctx.content_width - section.image.width) // 2
        ctx.image.paste(section.image, (x_pos, ctx.y_pos))
        ctx.y_pos += section.image.height

        # 绘制 alt 文本（如果有，居中显示）
        if section.alt_text:
            ctx.y_pos += self.SECTION_SPACING  # 图片和alt文本之间的间距
            # 计算文本居中位置
            extra_font_info = self.fontset.extra_font
            text_width = extra_font_info.get_text_width(section.alt_text)
            text_x = self.PADDING + (ctx.content_width - text_width) // 2
            ctx.y_pos += await self.text(
                ctx,
                (text_x, ctx.y_pos),
                [section.alt_text],
                self.fontset.extra_font,
                fill=self.EXTRA_COLOR,
            )

        ctx.y_pos += self.SECTION_SPACING

    async def _draw_extra(self, ctx: RenderContext, section: ExtraSectionData) -> None:
        """绘制额外信息"""
        if section.lines:
            ctx.y_pos += await self.text(
                ctx,
                (self.PADDING, ctx.y_pos),
                section.lines,
                self.fontset.extra_font,
                fill=self.EXTRA_COLOR,
            )
        if section.bold_lines:
            ctx.y_pos += await self.text(
                ctx,
                (self.PADDING, ctx.y_pos),
                section.bold_lines,
                self.fontset.extra_font,
                fill=self.TEXT_COLOR,
                stroke_width=1,
            )

    def _draw_repost(self, ctx: RenderContext, section: RepostSectionData) -> None:
        """绘制转发内容"""
        # 获取缩放后的转发图片
        repost_image = section.scaled_image
        # 转发框占满整个内容区域，左右和边缘对齐
        repost_x = self.PADDING
        repost_y = ctx.y_pos
        repost_width = ctx.content_width  # 转发框宽度等于内容区域宽度
        repost_height = section.height

        # 绘制转发背景（圆角矩形）
        self._draw_rounded_rectangle(
            ctx.image,
            (repost_x, repost_y, repost_x + repost_width, repost_y + repost_height),
            self.REPOST_BG_COLOR,
            radius=8,
        )

        # 绘制转发边框
        self._draw_rounded_rectangle_border(
            ctx.draw,
            (repost_x, repost_y, repost_x + repost_width, repost_y + repost_height),
            self.REPOST_BORDER_COLOR,
            radius=8,
            width=1,
        )

        # 转发图片在转发容器中居中
        card_x = repost_x + (repost_width - repost_image.width) // 2
        card_y = repost_y + self.REPOST_PADDING

        # 将缩放后的转发图片贴到主画布上
        ctx.image.paste(repost_image, (card_x, card_y))
        ctx.y_pos += repost_height + self.SECTION_SPACING

    def _draw_image_grid(
        self, ctx: RenderContext, section: ImageGridSectionData
    ) -> None:
        """绘制图片网格"""
        images = section.images
        cols = section.cols
        rows = section.rows
        has_more = section.has_more
        remaining_count = section.remaining_count

        if not images:
            return

        # 计算每个图片的尺寸和间距
        available_width = ctx.content_width  # 可用宽度
        img_spacing = self.IMAGE_GRID_SPACING

        # 根据图片数量计算每个图片的尺寸
        if len(images) == 1:
            # 单张图片，使用完整的可用宽度，与视频封面保持一致
            max_img_size = available_width
        else:
            # 多张图片，统一使用间距计算，确保所有间距相同
            num_gaps = cols + 1  # 2列有3个间距，3列有4个间距
            calculated_size = (available_width - img_spacing * num_gaps) // cols
            max_img_size = (
                self.IMAGE_2_GRID_SIZE if cols == 2 else self.IMAGE_3_GRID_SIZE
            )
            max_img_size = min(calculated_size, max_img_size)

        current_y = ctx.y_pos

        for row in range(rows):
            row_start = row * cols
            row_end = min(row_start + cols, len(images))
            row_images = images[row_start:row_end]

            # 计算这一行的最大高度
            max_height = max(img.height for img in row_images)

            # 绘制这一行的图片
            for i, img in enumerate(row_images):
                # 统一使用间距计算方式
                img_x = self.PADDING + img_spacing + i * (max_img_size + img_spacing)
                img_y = current_y + img_spacing  # 每行上方都有间距

                # 居中放置图片
                y_offset = (max_height - img.height) // 2
                ctx.image.paste(img, (img_x, img_y + y_offset))

                # 如果是最后一张图片且有更多图片，绘制+N效果
                if (
                    has_more
                    and row == rows - 1
                    and i == len(row_images) - 1
                    and len(images) == self.MAX_IMAGES_DISPLAY
                ):
                    self._draw_more_indicator(
                        ctx.image,
                        img_x,
                        img_y,
                        max_img_size,
                        max_height,
                        remaining_count,
                    )

            current_y += img_spacing + max_height

        ctx.y_pos = current_y + img_spacing + self.SECTION_SPACING

    def _draw_more_indicator(
        self,
        image: PILImage,
        img_x: int,
        img_y: int,
        img_width: int,
        img_height: int,
        count: int,
    ):
        """在图片上绘制+N指示器"""
        draw = ImageDraw.Draw(image)

        # 创建半透明黑色遮罩（透明度 1/4）
        overlay = Image.new("RGBA", (img_width, img_height), (0, 0, 0, 0))
        overlay_draw = ImageDraw.Draw(overlay)
        overlay_draw.rectangle(
            (0, 0, img_width - 1, img_height - 1), fill=(0, 0, 0, 100)
        )

        # 将遮罩贴到图片上
        image.paste(overlay, (img_x, img_y), overlay)

        # 绘制+N文字
        text = f"+{count}"
        font_info = self.fontset.indicator_font
        # 计算文字位置（居中）
        text_width = font_info.get_text_width(text)
        text_x = img_x + (img_width - text_width) // 2
        text_y = img_y + (img_height - font_info.line_height) // 2

        # 绘制50%透明白色文字
        font_info.draw_text(draw, (text_x, text_y), text, (255, 255, 255))

    def _draw_rounded_rectangle(
        self,
        image: PILImage,
        bbox: tuple[int, int, int, int],
        fill_color: Color,
        radius: int = 8,
    ):
        """绘制圆角矩形"""
        x1, y1, x2, y2 = bbox
        draw = ImageDraw.Draw(image)

        # 绘制主体矩形
        draw.rectangle((x1 + radius, y1, x2 - radius, y2), fill=fill_color)
        draw.rectangle((x1, y1 + radius, x2, y2 - radius), fill=fill_color)

        # 绘制四个圆角
        draw.pieslice(
            (x1, y1, x1 + 2 * radius, y1 + 2 * radius), 180, 270, fill=fill_color
        )
        draw.pieslice(
            (x2 - 2 * radius, y1, x2, y1 + 2 * radius), 270, 360, fill=fill_color
        )
        draw.pieslice(
            (x1, y2 - 2 * radius, x1 + 2 * radius, y2), 90, 180, fill=fill_color
        )
        draw.pieslice(
            (x2 - 2 * radius, y2 - 2 * radius, x2, y2), 0, 90, fill=fill_color
        )

    def _draw_rounded_rectangle_border(
        self,
        draw: ImageDraw.ImageDraw,
        bbox: tuple[int, int, int, int],
        border_color: Color,
        radius: int = 8,
        width: int = 1,
    ):
        """绘制圆角矩形边框"""
        x1, y1, x2, y2 = bbox

        # 绘制主体边框
        draw.rectangle(
            (x1 + radius, y1, x2 - radius, y1 + width), fill=border_color
        )  # 上
        draw.rectangle(
            (x1 + radius, y2 - width, x2 - radius, y2), fill=border_color
        )  # 下
        draw.rectangle(
            (x1, y1 + radius, x1 + width, y2 - radius), fill=border_color
        )  # 左
        draw.rectangle(
            (x2 - width, y1 + radius, x2, y2 - radius), fill=border_color
        )  # 右

        # 绘制四个圆角边框
        draw.arc(
            (x1, y1, x1 + 2 * radius, y1 + 2 * radius),
            180,
            270,
            fill=border_color,
            width=width,
        )
        draw.arc(
            (x2 - 2 * radius, y1, x2, y1 + 2 * radius),
            270,
            360,
            fill=border_color,
            width=width,
        )
        draw.arc(
            (x1, y2 - 2 * radius, x1 + 2 * radius, y2),
            90,
            180,
            fill=border_color,
            width=width,
        )
        draw.arc(
            (x2 - 2 * radius, y2 - 2 * radius, x2, y2),
            0,
            90,
            fill=border_color,
            width=width,
        )

    def _wrap_text(
        self, text: str | None, max_width: int, font_info: FontInfo
    ) -> list[str]:
        """按当前字体测宽换行，保留 emoji 序列和行首标点规则。

        Args:
            text: 要处理的文本
            max_width: 最大宽度（像素）
            font_info: 字体信息对象

        Returns:
            换行后的文本列表
        """
        if not text:
            return []

        lines: list[str] = []
        paragraphs = text.splitlines()

        def is_punctuation(char: str) -> bool:
            """判断是否为不能为行首的标点符号"""
            return (
                char in "，。！？；：、）】》〉」』〕〗〙〛…—·" or char in ",.;:!?)]}"
            )

        for paragraph in paragraphs:
            if not paragraph:
                lines.append("")
                continue

            current_line = ""
            current_line_width = 0
            run_face = None
            run_text = ""
            run_width = 0.0

            for next_char, is_emoji in iter_text_units(paragraph):
                face = (
                    font_info.font_for(next_char)
                    if font_info.faces and not is_emoji
                    else None
                )
                if face is not None:
                    same_run = face is run_face
                    next_run = run_text + next_char if same_run else next_char
                    next_width = face.getlength(next_run)
                    char_width = next_width - (run_width if same_run else 0.0)
                else:
                    next_run = ""
                    next_width = 0.0
                    char_width = (
                        font_info.font.size if is_emoji
                        else font_info.get_char_width_fast(next_char)
                    )

                if (
                    current_line
                    and current_line_width + char_width > max_width
                    and (is_emoji or not is_punctuation(next_char))
                ):
                    lines.append(current_line)
                    current_line = ""
                    current_line_width = 0
                    if face is not None:
                        next_run = next_char
                        next_width = char_width = face.getlength(next_char)

                current_line += next_char
                current_line_width += char_width
                run_face, run_text, run_width = face, next_run, next_width

            # 保存最后一行
            if current_line:
                lines.append(current_line)

        return lines
