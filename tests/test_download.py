from asyncio import TimeoutError
from collections import defaultdict
from contextlib import asynccontextmanager
from errno import ECONNREFUSED, ENETUNREACH
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from aiohttp import ClientConnectorError

from core import download as download_module
from core.constants import COMMON_HEADER
from core.exception import DownloadConnectionRefusedException, DownloadException


BILIBILI_HEADERS = {
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, headers",
    [
        pytest.param("download_av_and_merge", BILIBILI_HEADERS, id="bilibili-dash"),
        pytest.param("streamd", BILIBILI_HEADERS, id="bilibili-single-stream"),
        pytest.param(
            "download_img", {"Referer": "https://www.pixiv.net/"}, id="pixiv-image"
        ),
        pytest.param(
            "download_file", {"Referer": "https://www.pixiv.net/"}, id="pixiv-zip"
        ),
        pytest.param(
            "download_av_and_merge",
            {
                "Referer": "https://www.instagram.com/",
                "Origin": "https://www.instagram.com",
            },
            id="instagram-dash",
        ),
        pytest.param("download_video", None, id="default-headers"),
        pytest.param("download_audio", {}, id="empty-headers"),
    ],
)
async def test_stream_download_retries_with_original_headers(
    monkeypatch, tmp_path, method, headers
):
    if headers:
        headers = {
            **headers,
            "User-Agent": "test-agent",
            "Accept": "application/octet-stream",
        }
    original_headers = headers.copy() if headers is not None else None
    expected_headers = original_headers or COMMON_HEADER.copy()
    proxy = "http://proxy.example:8080"
    payload = b"media"
    requests = defaultdict(list)

    async def iter_chunked(_size):
        yield payload

    @asynccontextmanager
    async def get(url, *, headers, allow_redirects, proxy):
        requests[url].append((headers.copy(), allow_redirects, proxy))
        if len(requests[url]) == 1:
            raise TimeoutError
        yield SimpleNamespace(
            status=200,
            content_length=len(payload),
            content=SimpleNamespace(iter_chunked=iter_chunked),
        )

    monkeypatch.setattr(
        download_module, "ClientSession", MagicMock(return_value=SimpleNamespace(get=get))
    )
    monkeypatch.setattr(download_module, "sleep", AsyncMock())
    monkeypatch.setattr(download_module.Downloader, "get_progress_bar", MagicMock())
    warning = MagicMock()
    monkeypatch.setattr(download_module.logger, "warning", warning)
    downloader = download_module.Downloader(
        SimpleNamespace(
            cache_dir=tmp_path, source_max_size=1, download_timeout=1, download_retry_times=1
        )
    )
    urls = ["https://cdn.example/media"]
    kwargs = {"proxy": proxy}
    if headers is not None:
        kwargs["headers"] = headers

    if method == "download_av_and_merge":
        urls.append("https://cdn.example/audio")
        kwargs["output_path"] = tmp_path / "merged.mp4"

        async def merge_av(*, v_path, a_path, output_path):
            output_path.write_bytes(v_path.read_bytes() + a_path.read_bytes())

        monkeypatch.setattr(download_module, "merge_av", merge_av)

    path = await getattr(downloader, method)(*urls, **kwargs)

    assert path.read_bytes() == payload * len(urls)
    assert headers == original_headers
    assert requests == {url: [(expected_headers, True, proxy)] * 2 for url in urls}
    assert warning.call_args_list == [
        call("媒体下载将在 0.5 秒后重试（1/1），原因：TimeoutError")
    ] * len(urls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_number, expected_error",
    [(ECONNREFUSED, DownloadConnectionRefusedException), (ENETUNREACH, DownloadException)],
)
async def test_stream_download_classifies_final_connection_error(
    monkeypatch, tmp_path, error_number, expected_error
):
    url = "https://cdn.example/media"
    connection = SimpleNamespace(host="cdn.example", port=443, ssl=True)
    error = ClientConnectorError(connection, OSError(error_number, "mock connection error"))
    request = MagicMock(side_effect=error)
    monkeypatch.setattr(
        download_module, "ClientSession", MagicMock(return_value=SimpleNamespace(get=request))
    )
    monkeypatch.setattr(download_module, "safe_unlink", AsyncMock())
    monkeypatch.setattr(download_module, "sleep", AsyncMock())
    monkeypatch.setattr(download_module, "logger", MagicMock())
    downloader = download_module.Downloader(
        SimpleNamespace(
            cache_dir=tmp_path, source_max_size=1, download_timeout=1, download_retry_times=2
        )
    )

    with pytest.raises(expected_error) as raised:
        await downloader.streamd(url)

    assert type(raised.value) is expected_error
    assert raised.value.__cause__ is error
    assert request.call_count == 3
