import json
import mimetypes
import re
import time
from pathlib import Path

from . import transfers
from .auth import CloudSession
from .errors import APIError


_USER = "/drive/v2/user"
_TRASH = "/drive/user/trash"


def _id(value: object) -> str:
    if not re.fullmatch(r"0|[1-9][0-9]*", str(value)):
        raise APIError("云盘 ID 必须是十进制数字。")
    return str(value)


def _name(value: str) -> str:
    if (
        not value
        or value != value.strip()
        or value in (".", "..", "...")
        or len(value) > 200
        or re.search(r'[/\\:*?<>|"\x00-\x1f]', value)
    ):
        raise APIError("文件名或目录名无效。")
    return value


def _record(data: dict) -> dict:
    # 详情可能含临时下载地址和存储密钥，只返回文件元数据。
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise APIError("云盘返回的文件信息不完整。")
    keys = ("name", "type", "size", "sha1", "label", "createTime", "modifyTime", "existed")
    record = {key: data[key] for key in keys if key in data}
    record["id"] = _id(data.get("id"))
    if "parentId" in data:
        record["parentId"] = _id(data["parentId"])
    return record


def _page(data: dict, key: str = "records") -> dict:
    if not isinstance(data.get(key), list) or not isinstance(data.get("hasMore"), bool):
        raise APIError("云盘返回的分页信息无效。")
    result = {"records": [_record(r) for r in data[key]], "hasMore": data["hasMore"]}
    if "allCount" in data:
        result["allCount"] = data["allCount"]
    if "cursor" in data:
        result["cursor"] = data["cursor"]
    return result


def _paging(page: int, limit: int) -> dict:
    if page < 1 or not 1 <= limit <= 500:
        raise APIError("页码从 1 开始，每页可取 1 到 500 条记录。")
    return {"pageNo": page, "limit": limit, "order": "NAME", "reverse": "true", "type": ""}


class MiDrive(CloudSession):
    """小米云盘客户端。文件和目录可用 ID 或从根目录开始的路径指定。"""

    _command = "midrive"
    _service = "云盘"
    _errors = {
        10002: "名称无效",
        10008: "参数无效",
        11002: "文件或目录不存在",
        11003: "不能复制到原目录",
        11005: "目标位置有同名项目",
        11010: "不能将目录移入自身或其子目录",
        50005: "上传提交失败",
    }

    def _resolve(self, value: str) -> str:
        if not str(value).startswith("/"):
            return _id(value)
        current = "0"
        if value == "/":
            return current
        for part in value.strip("/").split("/"):
            _name(part)
            page = 1
            while True:
                result = self.list_files(current, page, 500)
                match = next(
                    (r for r in result["records"] if r["name"].casefold() == part.casefold()), None
                )
                if match:
                    current = match["id"]
                    break
                if not result["hasMore"] or not result["records"]:
                    raise self._error(11002)
                page += 1
        return current

    def _item_id(self, value: str) -> str:
        item_id = self._resolve(value)
        if item_id == "0":
            raise APIError("此操作不适用于根目录。")
        return item_id

    def quota(self) -> dict:
        """查询小米云空间的总容量和用量，单位为字节。"""
        data = self._request("/status/alldetail")
        try:
            total, used = int(data["totalQuota"]), int(data["used"])
        except (KeyError, TypeError, ValueError):
            raise APIError("云盘未返回有效的容量信息。") from None
        return {"total": total, "used": used, "free": max(0, total - used)}

    def list_files(self, parent_id: str = "0", page: int = 1, limit: int = 100) -> dict:
        """列出指定目录的一页内容。根目录为 0 或 /，页码从 1 开始。"""
        params = _paging(page, limit)
        params["parentId"] = self._resolve(parent_id)
        return _page(self._request(f"{_USER}/folders/children", params=params))

    def search(self, query: str, page: int = 1, limit: int = 100) -> dict:
        """按名称搜索整个云盘中的文件和目录，页码从 1 开始。"""
        if not query.strip():
            raise APIError("搜索关键词不能为空。")
        params = _paging(page, limit)
        params.update(queryString=query, label="")
        return _page(self._request(f"{_USER}/search", params=params))

    def _detail(self, item_id: str) -> dict:
        try:
            data = self._request(f"{_USER}/files/{item_id}")
        except APIError as exc:
            if exc.code != 11002:
                raise
            data = self._request(f"{_USER}/folders/detail", params={"id": item_id})
        if _id(data.get("id")) != item_id:
            raise APIError("云盘返回了不同的文件 ID。")
        return data

    def get_info(self, file_id: str) -> dict:
        """按 ID 或绝对路径查询文件或目录的元数据。"""
        item_id = self._resolve(file_id)
        if item_id == "0":
            return {"id": "0", "name": "/", "type": "folder"}
        return _record(self._detail(item_id))

    def create_folder(self, name: str, parent_id: str = "0") -> dict:
        """在指定父目录创建目录。已有同名目录时返回该目录。"""
        form = {"name": _name(name), "parentId": self._resolve(parent_id)}
        return _record(self._request(f"{_USER}/folders/create", form=form))

    def rename(self, file_id: str, new_name: str) -> dict:
        """按 ID 或绝对路径重命名文件或目录。"""
        form = {"newName": _name(new_name), "id": self._item_id(file_id), "channel": "WEB"}
        self._request(f"{_USER}/records/rename", form=form)
        return {"id": form["id"], "name": new_name}

    def _manage(self, operation: str, file_id: str, parent_id: str | None = None) -> dict:
        item_id = self._item_id(file_id)
        item = self.get_info(item_id)
        if not item.get("type"):
            raise APIError("云盘未返回文件类型。")
        record = {"id": item_id, "type": item["type"]}
        if parent_id is not None:
            record["parentId"] = self._resolve(parent_id)
        elif item["type"] == "folder":
            children = self.list_files(item_id, limit=1)
            if children["records"] or children["hasMore"] or children.get("allCount"):
                raise APIError("为保护目录内容，只允许移除空目录。")
        task = self._request(
            f"{_USER}/records/filemanager",
            form={"operateType": operation, "operateRecords": json.dumps([record])},
        )
        if not task.get("taskId"):
            raise APIError("云盘未返回任务 ID。")
        interval = task.get("interval")
        delay = min(5, max(0.1, interval / 1000)) if isinstance(interval, int) else 0.2
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            result = self._request(f"{_USER}/records/taskquery", params={"taskId": task["taskId"]})
            if result.get("status") == "RUNNING":
                time.sleep(delay)
                continue
            failures = result.get("failedRecords")
            if failures:
                if isinstance(failures, list) and isinstance(failures[0], dict):
                    raise self._error(failures[0].get("errCode") or failures[0].get("code"))
                raise APIError("云盘任务有失败的记录。")
            if result.get("status") != "SUCCESS" or result.get("errCode"):
                raise self._error(result.get("errCode"))
            return {"sourceId": item_id, "operation": operation, "status": "SUCCESS"}
        raise APIError("等待云盘任务超时。任务可能仍在执行，请先检查结果。")

    def move(self, file_id: str, parent_id: str) -> dict:
        """将文件或目录移动到目标目录。遇到同名项目时，云盘可能自动改名。"""
        return self._manage("MOVE", file_id, parent_id)

    def copy(self, file_id: str, parent_id: str) -> dict:
        """将文件或目录复制到目标目录，返回源 ID 和任务结果。"""
        return self._manage("COPY", file_id, parent_id)

    def trash(self, file_id: str) -> dict:
        """把文件移入回收站，或移除空目录。空目录无法单独恢复。"""
        return self._manage("DELETE", file_id)

    def list_trash(self, cursor: str = "") -> dict:
        """列出一页回收站内容，用上页返回的 cursor 获取下一页。"""
        return _page(self._request(_TRASH, params={"cursor": cursor}), "list")

    def restore(self, file_id: str) -> dict:
        """按回收站中的文件 ID 恢复文件。"""
        item_id = _id(file_id)
        if item_id == "0":
            raise APIError("回收站文件 ID 不能为 0。")
        self._request(f"{_TRASH}/{item_id}/restore", form={})
        return {"id": item_id, "status": "SUCCESS"}

    def download(self, file_id: str, local_path: str | Path) -> dict:
        """下载文件到指定的新文件，校验大小和 SHA-1，不覆盖已有文件。"""
        data = self._detail(self._item_id(file_id))
        record = _record(data)
        transfers.download(data, Path(local_path))
        return record

    def upload(self, local_path: str | Path, parent_id: str = "0", name: str | None = None) -> dict:
        """向指定目录上传非空文件。默认使用本地文件名，返回云盘中的实际记录。"""
        source = Path(local_path)
        filename = _name(source.name if name is None else name)
        if not source.is_file():
            raise APIError("上传源必须是本地普通文件。")
        if self.auth_data_path.exists() and source.samefile(self.auth_data_path):
            raise APIError("不能上传认证文件。")
        parent = self._resolve(parent_id)
        with source.open("rb") as stream:
            size, digest, blocks = transfers.hash_blocks(stream)
            modified = source.stat().st_mtime_ns // 1_000_000
            metadata = {
                "fileName": filename,
                "size": size,
                "sha1": digest,
                "mimeType": mimetypes.guess_type(filename)[0] or "application/octet-stream",
                "channel": "WEB",
                "parentId": parent,
                "localCreateTime": modified,
                "localModifyTime": modified,
                "exifInfo": {},
            }
            options = {"temp": "false", "isClientUploadThumbnail": "false"}
            created = self._request(
                f"{_USER}/files/create",
                form={
                    **options,
                    "data": json.dumps(metadata),
                    "kss": json.dumps({"block_infos": blocks, "splitSize": transfers.BLOCK_SIZE}),
                },
            )
            if created.get("exists") is True:
                result = created
            else:
                if not created.get("uploadId"):
                    raise APIError("云盘未返回上传 ID。")
                commit = transfers.upload_blocks(stream, blocks, created.get("kss"))
                result = self._request(
                    f"{_USER}/files/commit",
                    form={
                        **options,
                        "parentId": parent,
                        "uploadId": created["uploadId"],
                        "file_meta": commit["file_meta"],
                        "commit_metas": json.dumps(commit["commit_metas"]),
                    },
                )
        info = self.get_info(_id(result.get("id")))
        if info.get("sha1") != digest or info.get("size") != size or info.get("parentId") != parent:
            raise APIError("上传结果与本地文件或目标目录不符，请检查云盘。")
        return info
