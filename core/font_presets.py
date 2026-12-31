import asyncio
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import OpenerDirector, ProxyHandler, build_opener

from astrbot.api import logger
from PIL import ImageFont


PRESET_FONT_FILES = {
    "ko": "NotoSansKR[wght].ttf",
    "ja": "NotoSansJP[wght].ttf",
}
_SOURCE = "https://raw.githubusercontent.com/google/fonts/main/ofl"
_MAX_FONT_BYTES = 24 * 1024 * 1024
_MAX_LICENSE_BYTES = 64 * 1024


def preset_font_path(filename: str) -> Path:
    family = filename.split("[", 1)[0].lower()
    return Path("files", "font_settings", "presets", family, filename)


async def download_font_presets(
    data_dir: Path, selected: list[str], proxy: str | None
) -> None:
    targets = (
        data_dir / preset_font_path(filename)
        for language, filename in PRESET_FONT_FILES.items()
        if language in selected
    )
    await asyncio.gather(
        *(
            asyncio.to_thread(_download_font, target, proxy)
            for target in targets
            if not target.is_file()
        )
    )


def _download_font(target: Path, proxy: str | None) -> None:
    filename = target.name
    source = f"{_SOURCE}/{target.parent.name}"
    try:
        opener = build_opener(ProxyHandler({"https": proxy} if proxy else {}))
        font = _read_file(opener, f"{source}/{quote(filename)}", _MAX_FONT_BYTES)
        license_text = _read_file(opener, f"{source}/OFL.txt", _MAX_LICENSE_BYTES)
        _save_font(target, font, license_text)
    except (HTTPException, OSError, ValueError) as exc:
        logger.warning(f"预设字体 {filename} 下载失败 ({type(exc).__name__}): {exc}")
    else:
        logger.info(f"预设字体 {filename} 已下载")


def _read_file(opener: OpenerDirector, url: str, size_limit: int) -> bytes:
    with opener.open(url, timeout=15) as response:
        content_length = response.headers.get("Content-Length", "")
        data = response.read(size_limit + 1)
    if len(data) > size_limit:
        raise ValueError("文件超出下载大小限制")
    if content_length.isdecimal() and len(data) != int(content_length):
        raise ValueError("下载的文件不完整")
    return data


def _save_font(target: Path, font: bytes, license_text: bytes) -> None:
    if b"SIL OPEN FONT LICENSE" not in license_text:
        raise ValueError("无法识别字体许可证")

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        staging = Path(folder)
        font_file = staging / target.name
        license_file = staging / "OFL.txt"
        font_file.write_bytes(font)
        ImageFont.truetype(font_file, 24)
        license_file.write_bytes(license_text)
        license_file.replace(target.parent / license_file.name)
        font_file.replace(target)
