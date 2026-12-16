
import json
import re
from typing import Any, ClassVar

from aiohttp import ClientError
from msgspec import Struct, ValidationError, convert, field
from yarl import URL

from astrbot.api import logger

from ..config import PluginConfig
from ..cookie import CookieJar
from ..download import Downloader
from .base import BaseParser, ParseException, Platform, handle


class XHSParser(BaseParser):
    # 平台信息
    platform: ClassVar[Platform] = Platform(name="xhs", display_name="小红书")

    _short_hosts = frozenset({"xhslink.com", "www.xhslink.com"})
    _note_hosts = frozenset({"xiaohongshu.com", "www.xiaohongshu.com"})
    _max_redirects = 5
    _redirect_statuses = (301, 302, 303, 307, 308)

    mobile_page_headers: ClassVar[dict[str, str]] = {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
            "AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1"
        ),
        "Accept": "text/html,application/xhtml+xml,*/*",
    }

    def __init__(self, config: PluginConfig, downloader: Downloader):
        super().__init__(config, downloader)
        self.mycfg = config.parser.xhs
        self.cookies = self.mycfg.cookies
        self.headers.update(
            {
                "accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
                    "image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"
                )
            }
        )
        self.ios_headers.update(
            {
                "origin": "https://www.xiaohongshu.com",
                "x-requested-with": "XMLHttpRequest",
                "sec-fetch-site": "same-origin",
                "sec-fetch-mode": "cors",
                "sec-fetch-dest": "empty",
            }
        )
        self.cookiejar = CookieJar(config, self.mycfg, domain="xiaohongshu.com")
        if self.cookiejar.cookies_str:
            self.headers["cookie"] = self.cookiejar.cookies_str
            self.ios_headers["cookie"] = self.cookiejar.cookies_str

    @handle("xhslink.com", r"xhslink\.com/[A-Za-z0-9._?%&+=/#@-]+")
    async def _parse_short_link(self, searched: re.Match[str]):
        url = f"https://{searched.group(0)}"
        for headers, max_hops in (
            (self.ios_headers, 1),
            (self.mobile_page_headers, self._max_redirects),
        ):
            current = url
            for _ in range(max_hops):
                try:
                    location = await self.get_redirect_url(current, headers=headers)
                    if location == current:
                        break
                    target = self._redirect_target(
                        current, location, self._short_hosts | self._note_hosts
                    )
                except ParseException:
                    break

                current = str(target)
                if target.host not in self._note_hosts:
                    continue
                try:
                    keyword, note = self.search_url(current)
                except ParseException:
                    continue
                if keyword == "xiaohongshu.com":
                    return await self.parse(keyword, note)
        raise ParseException("小红书短链未跳转到笔记页面")

    @staticmethod
    def _redirect_target(current: str, location: str, allowed_hosts: frozenset[str]) -> URL:
        try:
            target = URL(current).join(URL(location))
            if (
                target.scheme == "https"
                and target.host in allowed_hosts
                and target.user is None
                and target.password is None
                and target.port == 443
            ):
                return target
        except ValueError:
            pass
        raise ParseException("小红书链接跳转到不支持的地址")

    # https://www.xiaohongshu.com/discovery/item/68e8e3fa00000000030342ec?app_platform=android&ignoreEngage=true&app_version=9.6.0&share_from_user_hidden=true&xsec_source=app_share&type=normal&xsec_token=CBW9rwIV2qhcCD-JsQAOSHd2tTW9jXAtzqlgVXp6c52Sw%3D&author_share=1&xhsshare=QQ&shareRedId=ODs3RUk5ND42NzUyOTgwNjY3OTo8S0tK&apptime=1761372823&share_id=3b61945239ac403db86bea84a4f15124&share_channel=qq
    @handle(
        "xiaohongshu.com",
        r"(explore|discovery/item)/(?P<query>(?P<xhs_id>[0-9a-zA-Z]+)\?[A-Za-z0-9._%&+=/#@-]+)",
    )
    async def _parse_common(self, searched: re.Match[str]):
        xhs_domain = "https://www.xiaohongshu.com"
        query, xhs_id = searched.group("query", "xhs_id")

        try:
            return await self.parse_explore(f"{xhs_domain}/explore/{query}", xhs_id)
        except Exception as e:
            logger.warning(
                f"parse_explore failed, error: {e}, fallback to parse_discovery"
            )
            return await self.parse_discovery(f"{xhs_domain}/discovery/item/{query}")

    async def parse_explore(self, url: str, xhs_id: str):
        html = await self._get_note_page(url, self.headers)
        json_obj = self._extract_initial_state_json(html)

        # ["note"]["noteDetailMap"][xhs_id]["note"]
        note_data = json_obj.get("note", {}).get("noteDetailMap", {}).get(xhs_id, {}).get("note", {})
        if not note_data:
            raise ParseException("can't find note detail in json_obj")

        class Image(Struct):
            urlDefault: str

        class User(Struct):
            nickname: str
            avatar: str

        class NoteDetail(Struct):
            type: str
            title: str
            desc: str
            user: User
            imageList: list[Image] = field(default_factory=list)
            video: Video | None = None

            @property
            def nickname(self) -> str:
                return self.user.nickname

            @property
            def avatar_url(self) -> str:
                return self.user.avatar

            @property
            def image_urls(self) -> list[str]:
                return [item.urlDefault for item in self.imageList]

            @property
            def video_url(self) -> str | None:
                if self.type != "video" or not self.video:
                    return None
                return self.video.video_url

        note_detail = convert(note_data, type=NoteDetail)

        contents = []
        # 添加视频内容
        if video_url := note_detail.video_url:
            # 使用第一张图片作为封面
            cover_url = note_detail.image_urls[0] if note_detail.image_urls else None
            contents.append(self.create_video_content(video_url, cover_url))

        # 添加图片内容
        elif image_urls := note_detail.image_urls:
            contents.extend(self.create_image_contents(image_urls))

        # 构建作者
        author = self.create_author(note_detail.nickname, note_detail.avatar_url)

        return self.result(
            title=note_detail.title,
            text=note_detail.desc,
            author=author,
            contents=contents,
            url=url,
        )

    async def _get_note_page(self, url: str, headers: dict[str, str]) -> str:
        current = str(self._redirect_target(url, url, self._note_hosts))
        for _ in range(self._max_redirects + 1):
            async with self.session.get(current, headers=headers, allow_redirects=False) as resp:
                if resp.status == 200:
                    return await resp.text()
                location = resp.headers.get("Location")
                if resp.status not in self._redirect_statuses or not location:
                    raise ParseException(f"小红书笔记页面请求失败 (HTTP {resp.status})")
                current = str(self._redirect_target(current, location, self._note_hosts))
        raise ParseException("小红书笔记页面重定向次数过多")

    async def _get_discovery_note(
        self, url: str
    ) -> "tuple[DiscoveryNote, DiscoveryPreload | None]":
        last_error = None
        for headers in (self.ios_headers, self.mobile_page_headers):
            try:
                state = self._extract_initial_state_json(
                    await self._get_note_page(url, headers)
                )
                note = state.get("noteData") if isinstance(state, dict) else None
                data = note.get("data") if isinstance(note, dict) else None
                if not isinstance(data, dict):
                    continue

                note_data = convert(data.get("noteData"), type=DiscoveryNote)
                preload_data = note.get("normalNotePreloadData")
                preload = None
                if note_data.video_url and preload_data:
                    preload = convert(preload_data, type=DiscoveryPreload)
                return note_data, preload
            except (
                ClientError,
                TimeoutError,
                UnicodeError,
                ParseException,
                json.JSONDecodeError,
                ValidationError,
            ) as error:
                last_error = error
                logger.debug(f"小红书备用页面解析失败: {type(error).__name__}")
        raise ParseException("小红书页面未返回可解析的笔记数据") from last_error

    async def parse_discovery(self, url: str):
        note_data, preload = await self._get_discovery_note(url)

        contents = []
        if video_url := note_data.video_url:
            img_urls = preload.image_urls if preload else note_data.image_urls
            cover_url = img_urls[0] if img_urls else None
            contents.append(self.create_video_content(video_url, cover_url))
        elif img_urls := note_data.image_urls:
            contents.extend(self.create_image_contents(img_urls))

        return self.result(
            title=note_data.title,
            author=self.create_author(note_data.user.nickName, note_data.user.avatar),
            contents=contents,
            text=note_data.desc,
            timestamp=note_data.time // 1000,
        )

    def _extract_initial_state_json(self, html: str) -> dict[str, Any]:
        pattern = r"window\.__INITIAL_STATE__=(.*?)</script>"
        matched = re.search(pattern, html)
        if not matched:
            raise ParseException("小红书页面缺少初始数据")

        json_str = matched.group(1).replace("undefined", "null")
        return json.loads(json_str)


class Stream(Struct):
    h264: list[dict[str, Any]] | None = None
    h265: list[dict[str, Any]] | None = None
    av1: list[dict[str, Any]] | None = None
    h266: list[dict[str, Any]] | None = None


class Media(Struct):
    stream: Stream


class Video(Struct):
    media: Media

    @property
    def video_url(self) -> str | None:
        stream = self.media.stream

        # h264 有水印，h265 无水印
        if stream.h265:
            return stream.h265[0]["masterUrl"]
        elif stream.h264:
            return stream.h264[0]["masterUrl"]
        elif stream.av1:
            return stream.av1[0]["masterUrl"]
        elif stream.h266:
            return stream.h266[0]["masterUrl"]
        return None


class DiscoveryImage(Struct):
    url: str
    urlSizeLarge: str | None = None


class DiscoveryUser(Struct):
    nickName: str
    avatar: str


class DiscoveryNote(Struct):
    type: str
    title: str
    desc: str
    user: DiscoveryUser
    time: int
    lastUpdateTime: int
    imageList: list[DiscoveryImage] = field(default_factory=list)
    video: Video | None = None

    @property
    def image_urls(self) -> list[str]:
        return [item.url for item in self.imageList]

    @property
    def video_url(self) -> str | None:
        if self.type != "video" or not self.video:
            return None
        return self.video.video_url


class DiscoveryPreload(Struct):
    title: str
    desc: str
    imagesList: list[DiscoveryImage] = field(default_factory=list)

    @property
    def image_urls(self) -> list[str]:
        return [item.urlSizeLarge or item.url for item in self.imagesList]
