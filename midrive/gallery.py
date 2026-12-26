import json
import mimetypes
import re
import time
from pathlib import Path

from . import transfers
from .auth import CloudSession
from .errors import APIError, LoginError


_SYSTEM_ALBUMS = {"1": "相机", "2": "截屏", "1000": "私密"}


def _id(value: object) -> str:
    if not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise APIError("相册和媒体 ID 必须是正整数。")
    return str(value)


def _album_id(value: object) -> str:
    album_id = _id(value)
    if album_id == "1000":
        raise APIError("请在小米官方客户端验证并访问私密相册。")
    return album_id


def _name(name: str) -> str:
    if (
        not isinstance(name, str)
        or not name
        or name != name.strip()
        or name.startswith((".", "_"))
        or re.search(r'[/\\":<>*?|@\x00-\x1f]', name)
        or len(name.encode("utf-16-le")) > 40  # 网页输入框限制为 20 个 UTF-16 代码单元。
        or name in _SYSTEM_ALBUMS.values()
        or name == "所有视频"
    ):
        raise APIError("相册名称无效或与系统相册重名。")
    return name


def _album(item: dict) -> dict:
    album_id = _id(item.get("albumId"))
    name = item.get("name") or _SYSTEM_ALBUMS.get(album_id)
    if not isinstance(name, str) or not name:
        raise APIError("云相册未返回有效的相册名。")
    record = {"id": album_id, "name": name}
    for key in ("mediaCount", "lastUpdateTime"):
        if key in item:
            record[key] = item[key]
    return record


def _media(item: dict) -> dict:
    if not isinstance(item.get("fileName"), str) or not item["fileName"]:
        raise APIError("云相册未返回有效的媒体文件名。")
    keys = ("type", "size", "sha1", "mimeType", "dateTaken", "dateModified")
    record = {key: item[key] for key in keys if key in item}
    record.update(id=_id(item.get("id")), albumId=_id(item.get("groupId")), name=item["fileName"])
    return record


def _paging(page: int, limit: int) -> dict:
    if type(page) is not int or page < 1 or type(limit) is not int or not 1 <= limit <= 200:
        raise APIError("页码从 1 开始，每页可取 1 到 200 条记录。")
    return {"pageNum": page - 1, "pageSize": limit}


def _page(data: dict, key: str, parse) -> dict:
    # 空相册的末页只含 isLastPage 和 indexHash。
    last = data.get("isLastPage")
    items = data.get(key, [] if last is True else None)
    if (
        not isinstance(last, bool)
        or not isinstance(items, list)
        or not all(isinstance(item, dict) for item in items)
    ):
        raise APIError("云相册返回的分页信息无效。")
    return {"records": [parse(item) for item in items], "hasMore": bool(items) and not last}


def _album_result(data: dict, name: str, album_id: str | None = None) -> dict:
    content = data.get("content")
    if not isinstance(content, dict):
        raise APIError("云相册未返回相册信息，请先检查云端结果。")
    result_id = _id(content.get("id"))
    if (album_id is not None and result_id != album_id) or content.get("fileName", name) != name:
        raise APIError("相册 ID 或名称与请求不符，请先检查云端结果。")
    return {"id": result_id, "name": name}


def _trash_result(item: object, media_id: str, status: str) -> dict:
    if (
        not isinstance(item, dict)
        or str(item.get("id")) != media_id
        or item.get("status") != status
    ):
        raise APIError("云相册未确认媒体状态，请检查相册和回收站。")
    return {"id": media_id, "status": "SUCCESS"}


class MiGallery(CloudSession):
    """小米云相册客户端，与 MiDrive 共用登录凭据。"""

    _command = "migallery"
    _service = "云相册"
    _errors = {10008: "参数无效", 50006: "云空间不足", 50050: "媒体不存在或不可访问"}

    def list_albums(self, page: int = 1, limit: int = 20) -> dict:
        """列出一页个人相册，页码从 1 开始。"""
        params = _paging(page, limit)
        params.update(isShared="false", numOfThumbnails=1)
        data = self._request("/gallery/user/album/list", params=params)
        return _page(data, "albums", _album)

    def list_media(
        self,
        album_id: str | None = None,
        page: int = 1,
        limit: int = 100,
        *,
        videos_only: bool = False,
    ) -> dict:
        """列出一页照片和视频。省略相册 ID 时浏览云相册时间线。"""
        params = _paging(page, limit)
        if album_id is not None:
            params["albumId"] = _album_id(album_id)
        if videos_only:
            params["onlyVideo"] = "true"
        data = self._request("/gallery/user/galleries", params=params)
        return _page(data, "galleries", _media)

    def create_album(self, name: str) -> dict:
        """创建个人相册，返回相册 ID 和名称。"""
        data = self._request("/gallery/album/full", form={"fileName": _name(name)})
        return _album_result(data, name)

    def rename_album(self, album_id: str, new_name: str) -> dict:
        """重命名个人相册，不允许重命名系统相册。"""
        album_id = _id(album_id)
        if album_id in _SYSTEM_ALBUMS:
            raise APIError("不能重命名系统相册。")
        now = time.time_ns() // 1_000_000
        content = {
            "id": album_id,
            "fileName": _name(new_name),
            "type": "group",
            "status": "custom",
            "dateModified": now,
        }
        form = {"content": json.dumps(content, ensure_ascii=False), "ckey": now}
        return _album_result(self._request("/gallery/album/put", form=form), new_name, album_id)

    def _organize(self, media_id: str, album_id: str, *, move: bool) -> dict:
        media_id, album_id = _id(media_id), _album_id(album_id)
        if move:
            path, form = f"/gallery/image/{media_id}/move", {"albumId": album_id, "tag": 1}
        else:
            path, form = f"/gallery/full/{media_id}/copy", {"toAlbum": album_id, "tag": 1}
        data = self._request(path, form=form)
        content = data.get("content") or data.get("copyContent")
        if not isinstance(content, dict) or str(content.get("groupId")) != album_id:
            raise APIError("云相册未确认目标相册，请先检查云端结果。")
        return {"sourceId": media_id, "id": _id(content.get("id")), "albumId": album_id}

    def copy(self, media_id: str, album_id: str) -> dict:
        """复制照片或视频到目标相册，保留原件。"""
        return self._organize(media_id, album_id, move=False)

    def move(self, media_id: str, album_id: str) -> dict:
        """将照片或视频移出原相册，放入目标相册。"""
        return self._organize(media_id, album_id, move=True)

    def upload(self, local_path: str | Path, album_id: str) -> dict:
        """上传本地照片或视频到指定相册，返回云端媒体信息。"""
        album_id = _album_id(album_id)
        source = Path(local_path)
        if not source.is_file():
            raise APIError("上传源必须是本地普通文件。")
        if self.auth_data_path.exists() and source.samefile(self.auth_data_path):
            raise APIError("不能上传认证文件。")
        mime, encoding = mimetypes.guess_type(source.name)
        if encoding or not mime or not mime.startswith(("image/", "video/")):
            raise APIError("请选择带有图片或视频扩展名的文件。")
        kind = mime.split("/")[0]
        if source.stat().st_size >= (100 * 1024**2 if kind == "image" else 4 * 1024**3):
            raise APIError("图片必须小于 100 MiB，视频必须小于 4 GiB。")
        with source.open("rb") as stream:
            size, sha1, blocks = transfers.hash_blocks(stream)
            content = {
                "type": kind,
                "groupId": album_id,
                "mimeType": mime,
                "fileName": source.name,
                "title": source.stem,
                "sha1": sha1,
                "size": size,
                "dateModified": time.time_ns() // 1_000_000,
            }
            created = self._request(
                "/gallery/user/full",
                form={
                    "data": json.dumps({"content": content, "block_infos": blocks}),
                    "isClientUploadThumbnail": "false",
                },
            )
            item = created.get("content")
            if not isinstance(item, dict) or str(item.get("groupId")) != album_id:
                raise APIError("上传记录与目标相册不符，请先检查云端结果。")
            media_id = _id(item.get("id"))
            if created.get("fileExists") is not True:
                commit = transfers.upload_blocks(stream, blocks, created.get("kss"))
                result = self._request(
                    f"/gallery/user/full/{media_id}/storage",
                    form={"data": json.dumps({"kss": commit})},
                )
                item = result.get("content")
        if (
            not isinstance(item, dict)
            or str(item.get("id")) != media_id
            or str(item.get("groupId")) != album_id
            or item.get("size") != size
            or item.get("sha1") != sha1
        ):
            raise APIError("上传结果与本地文件或目标相册不符，请先检查云端结果。")
        return _media(item)

    def trash(self, media_id: str) -> dict:
        """将一张照片或一个视频移入云相册回收站。"""
        media_id = _id(media_id)
        item = self._request("/gallery/info/delete", form={"id": media_id})
        return _trash_result(item, media_id, "deleted")

    def list_trash(self, cursor: str = "0", limit: int = 50) -> dict:
        """列出一页回收站记录。首次查询使用 0，之后传入上一页的 cursor。"""
        cursor = str(cursor)
        if (
            not re.fullmatch(r"0|[1-9][0-9]{0,19}", cursor)
            or type(limit) is not int
            or not 1 <= limit <= 50
        ):
            raise APIError("回收站游标必须是非负整数，每页可取 1 到 50 条记录。")
        data = self._request("/gallery/deleted_v2", params={"maxTag": cursor, "limit": limit})
        last = data.get("lastPage")
        items = data.get("content", [] if last is True else None)
        if not isinstance(last, bool) or not isinstance(items, list):
            raise APIError("云相册返回的回收站分页信息无效。")
        next_cursor = str(data.get("syncTag", "0"))
        if not re.fullmatch(r"0|[1-9][0-9]{0,19}", next_cursor) or (
            not last and (next_cursor == "0" or (cursor != "0" and int(next_cursor) >= int(cursor)))
        ):
            raise APIError("云相册未返回有效的下一页游标。")
        records = []
        for item in items:
            if not isinstance(item, dict) or item.get("status") != "deleted":
                raise APIError("云相册返回的回收站记录无效。")
            record = _media(item)
            record.update(tag=_id(item.get("tag")), deleteTime=item.get("deleteTime"))
            records.append(record)
        return {"records": records, "hasMore": not last, "cursor": next_cursor}

    def restore(self, media_id: str) -> dict:
        """按媒体 ID 查找回收站中的当前删除记录并恢复。"""
        media_id = _id(media_id)
        cursor = "0"
        while True:
            page = self.list_trash(cursor)
            item = next((row for row in page["records"] if row["id"] == media_id), None)
            if item:
                break
            if not page["hasMore"]:
                raise APIError("回收站中未找到该照片或视频。")
            cursor = page["cursor"]
        auth = self._load()
        if not auth:
            raise LoginError("未登录，请运行 migallery login。")
        form = {"uuid": auth["userId"], "id": media_id, "tag": item["tag"]}
        data = self._request("/gallery/info/recovery", form=form)
        return _trash_result(data.get("content"), media_id, "custom")

    def download(self, media_id: str, local_path: str | Path, *, sha1: str | None = None) -> dict:
        """下载原件到新文件，可传入 list_media 返回的 sha1 校验内容。"""
        media_id = _id(media_id)
        target = Path(local_path)
        transfers.check_target(target)
        if sha1 is not None and (
            not isinstance(sha1, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha1)
        ):
            raise APIError("SHA-1 必须是 40 位十六进制字符串。")
        params = {"id": media_id, "callBack": "dl_img_cb"}
        data = self._request("/gallery/storage", params=params)
        return {"id": media_id, **transfers.download_media(data.get("url"), target, sha1)}
