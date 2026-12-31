from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from PIL import Image, ImageChops, ImageDraw

from core.data import GraphicsContent, ParseResult, Platform
from core.emoji import iter_text_units
from core.render import (
    ExtraSectionData,
    FontSet,
    GraphicsSectionData,
    HeaderSectionData,
    Renderer,
    TextSectionData,
    TitleSectionData,
)


@pytest.fixture
def renderer():
    renderer = object.__new__(Renderer)
    renderer.fontset = FontSet.new(renderer.DEFAULT_FONT_PATH)
    renderer._calculate_header_section = AsyncMock(
        return_value=HeaderSectionData(
            height=80, avatar=None, name_lines=["番剧/电影"],
            time_lines=["2026-10-06"], text_height=60,
        )
    )
    renderer._load_and_resize_cover = AsyncMock(return_value=None)
    renderer._calculate_graphics_section = AsyncMock(
        return_value=GraphicsSectionData(
            height=100, text_lines=[], image=Image.new("RGB", (100, 100)),
        )
    )
    return renderer


@pytest.mark.asyncio
@pytest.mark.parametrize("layout", [None, "bangumi", "unknown"])
@pytest.mark.parametrize("has_cover", [False, True])
async def test_card_layout_and_title_font(renderer, tmp_path, layout, has_cover):
    result = ParseResult(
        platform=Platform(name="bilibili", display_name="B站"),
        title="长标题需要正确换行" * 10,
        text="测试简介",
        contents=[GraphicsContent(tmp_path / "cover.png")] if has_cover else [],
        extra={"info": "评分：9.2"},
    )
    if layout is not None:
        result.extra["layout"] = layout

    sections = await renderer._calculate_sections(result, 750)
    expected = [HeaderSectionData]
    if has_cover and layout == "bangumi":
        expected.append(GraphicsSectionData)
    expected.append(TitleSectionData)
    if has_cover and layout != "bangumi":
        expected.append(GraphicsSectionData)
    expected.extend([TextSectionData, ExtraSectionData])
    assert [type(section) for section in sections] == expected

    title = next(section for section in sections if isinstance(section, TitleSectionData))
    expected_font = (
        renderer.fontset.large_title_font if layout == "bangumi"
        else renderer.fontset.title_font
    )
    assert title.font is expected_font
    assert title.font.font.size == (36 if layout == "bangumi" else 30)
    assert len(title.lines) > 1
    assert title.height == len(title.lines) * expected_font.line_height

    # 实际绘制使用与测量相同的字体，避免放大标题后重叠或截断
    renderer.text = AsyncMock(return_value=title.height)
    ctx = SimpleNamespace(y_pos=100)
    await renderer._draw_title(ctx, title.lines, title.font)
    assert renderer.text.await_args.args[3] is expected_font
    assert ctx.y_pos == 100 + title.height + renderer.SECTION_SPACING


def test_configured_fonts_render_missing_glyphs_and_measure_with_same_face(
    renderer, tmp_path
):
    filename = "files/font_settings/fallback_font_files/Test.ttf"
    font_path = tmp_path / filename
    font_path.parent.mkdir(parents=True)
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", "test"])
    builder.setupCharacterMap({ord("이"): "test"})
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0))
    pen.lineTo((500, 0))
    pen.lineTo((500, 500))
    pen.lineTo((0, 500))
    pen.closePath()
    builder.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "test": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (1000, 0), "test": (600, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Test Font", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    builder.save(font_path)

    renderer.cfg = SimpleNamespace(
        data_dir=tmp_path, fallback_font_files=[filename], preferred_font_files=[]
    )
    renderer.load_configured_resources()
    font = renderer.fontset.text_font
    fallback = font.font_for("이")
    assert fallback.getname()[0] == "Test Font"
    assert font.font_for("中") is font.font
    width = fallback.getlength("이이")
    assert renderer._wrap_text("이이이", width, font) == ["이이", "이"]
    assert font.get_text_width("中이") == font.font.getlength("中") + fallback.getlength("이")

    actual = Image.new("RGB", (100, 60), "white")
    expected = actual.copy()
    Renderer._draw_text_lines(
        actual, (0, 0), [list(iter_text_units("中이"))], font, (0, 0, 0), {}
    )
    draw = ImageDraw.Draw(expected)
    draw.text((0, font.baseline), "中", font=font.font, fill="black", anchor="ls")
    draw.text(
        (font.font.getlength("中"), font.baseline),
        "이", font=fallback, fill="black", anchor="ls",
    )
    assert ImageChops.difference(actual, expected).getbbox() is None

    renderer.cfg.preferred_font_files = [filename]
    renderer.load_configured_resources()
    font = renderer.fontset.text_font
    assert font.font.getname()[0] == "Test Font"
    assert font.font_for("中").getname()[0] != "Test Font"
