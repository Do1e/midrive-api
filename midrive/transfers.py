import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

import requests

from .errors import APIError


BLOCK_SIZE = 4 * 1024 * 1024


def _storage_url(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"https://(?:[a-zA-Z0-9-]+\.)+(?:mi\.com|xiaomi\.net|xiaomi\.com)(?::443)?/[^\s\\]+",
        value,
    ):
        raise APIError("小米云服务返回了不受信任的存储地址。")
    return value


def hash_blocks(stream: BinaryIO) -> tuple[int, str, list[dict]]:
    whole = hashlib.sha1(usedforsecurity=False)
    blocks = []
    while chunk := stream.read(BLOCK_SIZE):
        whole.update(chunk)
        blocks.append(
            {
                "size": len(chunk),
                "sha1": hashlib.sha1(chunk, usedforsecurity=False).hexdigest(),
                "md5": hashlib.md5(chunk, usedforsecurity=False).hexdigest(),
            }
        )
    if not blocks:
        raise APIError("小米云服务不支持上传空文件。")
    size = stream.tell()
    stream.seek(0)
    return size, whole.hexdigest(), blocks


def _upload_block(url: str, chunk: bytes) -> str:
    try:
        response = requests.post(
            url,
            data=chunk,
            headers={"Content-Type": "application/octet-stream"},
            timeout=(10, 120),
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise APIError(f"分块上传失败，HTTP {response.status_code}。")
        result = response.json()
    except (requests.RequestException, ValueError):
        raise APIError("无法上传分块或读取存储节点响应。") from None
    if not isinstance(result, dict) or result.get("stat") != "BLOCK_COMPLETED":
        raise APIError("存储节点未确认分块上传成功。")
    return result.get("commit_meta")


def upload_blocks(stream: BinaryIO, blocks: list[dict], kss: dict) -> dict:
    if not isinstance(kss, dict) or not kss.get("file_meta"):
        raise APIError("小米云服务未返回完整的上传参数。")
    nodes, metas = kss.get("node_urls"), kss.get("block_metas")
    if not isinstance(nodes, list) or not nodes or not isinstance(metas, list):
        raise APIError("小米云服务未返回存储节点或分块信息。")
    if len(metas) != len(blocks):
        raise APIError("小米云服务返回的分块数量与本地文件不符。")
    node = _storage_url(nodes[0]).rstrip("/")
    file_meta = kss["file_meta"]
    commits = []
    for block, meta in zip(blocks, metas):
        chunk = stream.read(BLOCK_SIZE)
        if hashlib.sha1(chunk, usedforsecurity=False).hexdigest() != block["sha1"]:
            raise APIError("上传期间本地文件发生变化。")
        if not isinstance(meta, dict):
            raise APIError("分块信息无效。")
        if meta.get("is_existed") == 1:
            commit = meta.get("commit_meta")
        elif meta.get("block_meta"):
            url = f"{node}/upload_block_chunk?chunk_pos=0&&file_meta={file_meta}&block_meta={meta['block_meta']}"
            commit = _upload_block(url, chunk)
        else:
            raise APIError("小米云服务未返回分块上传参数。")
        if not isinstance(commit, str) or not commit:
            raise APIError("存储节点未返回分块提交凭据。")
        commits.append({"commit_meta": commit})
    if stream.read(1):
        raise APIError("上传期间本地文件发生变化。")
    return {"file_meta": file_meta, "commit_metas": commits}


def check_target(target: Path) -> None:
    if target.exists() or target.is_symlink():
        raise APIError("目标文件已存在，请指定新文件名。")


def download(data: dict, target: Path) -> None:
    check_target(target)
    storage = data.get("storage")
    if (
        not isinstance(storage, dict)
        or not isinstance(data.get("sha1"), str)
        or not data["sha1"]
        or not isinstance(data.get("size"), int)
    ):
        raise APIError("缺少文件下载信息，请确认目标是可下载的文件。")
    _download(storage.get("downloadUrl"), target, data["size"], data["sha1"])


def download_media(url: object, target: Path, sha1: str | None) -> dict:
    # 存储节点返回 JSONP。只解析约定的回调参数，不执行脚本。
    try:
        response = requests.get(_storage_url(url), timeout=(10, 30), allow_redirects=False)
        if response.status_code != 200:
            raise APIError(f"获取原件下载信息失败，HTTP {response.status_code}。")
        match = re.fullmatch(r"dl_img_cb\((.*)\);?", response.text.strip(), re.DOTALL)
        data = json.loads(match[1]) if match else None
    except (requests.RequestException, ValueError):
        raise APIError("无法获取原件下载信息。") from None
    if not isinstance(data, dict) or not isinstance(data.get("meta"), str) or not data["meta"]:
        raise APIError("原件下载信息无效。")
    return _download(data.get("url"), target, None, sha1, form={"meta": data["meta"]})


def _download(
    url: object, target: Path, size: int | None, sha1: str | None, *, form: dict | None = None
) -> dict:
    url = _storage_url(url)
    request = requests.get if form is None else requests.post
    digest = hashlib.sha1(usedforsecurity=False)
    with TemporaryDirectory(dir=target.parent) as directory:
        temp = Path(directory) / "download"
        try:
            with request(
                url, data=form, stream=True, timeout=(10, 120), allow_redirects=False
            ) as response:
                if response.status_code != 200:
                    raise APIError(f"下载失败，HTTP {response.status_code}。")
                if size is None:
                    length = response.headers.get("Content-Length", "")
                    mime = response.headers.get("Content-Type", "").split(";")[0].lower()
                    if not re.fullmatch(r"[1-9][0-9]{0,18}", length) or not (
                        mime == "application/octet-stream" or mime.startswith(("image/", "video/"))
                    ):
                        raise APIError("原件下载响应缺少有效的文件大小或媒体类型。")
                    size = int(length)
                with temp.open("wb") as stream:
                    for chunk in response.iter_content(256 * 1024):
                        if stream.tell() + len(chunk) > size:
                            raise APIError("下载内容超过服务器声明的大小。")
                        stream.write(chunk)
                        digest.update(chunk)
        except requests.RequestException:
            raise APIError("下载中断，请重试。") from None
        actual = digest.hexdigest()
        if temp.stat().st_size != size or (sha1 is not None and actual != sha1.lower()):
            raise APIError("下载文件的大小或 SHA-1 校验失败。")
        # 校验后再创建目标文件。即使其他进程抢先创建同名文件，也不会覆盖它。
        temp.chmod(0o600)
        target.hardlink_to(temp)
    return {"size": size, "sha1": actual}
