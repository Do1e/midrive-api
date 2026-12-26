import argparse
import json
import sys
from pathlib import Path

from . import APIError, LoginError, MiDrive, MiGallery, __version__


def _paging(cmd, default, maximum):
    cmd.add_argument("--page", type=int, default=1, help="页码，从 1 开始")
    cmd.add_argument("--limit", type=int, default=default, help=f"每页条数，1 到 {maximum}")


def _drive_commands(command):
    command("quota", "查询云空间容量（字节）", MiDrive.quota)
    listing = command("ls", "列出目录内容", MiDrive.list_files)
    listing.add_argument("parent_id", nargs="?", default="0", help="目录 ID 或绝对路径")
    search = command("search", "按名称搜索整个云盘", MiDrive.search)
    search.add_argument("query", help="搜索关键词")
    for cmd in (listing, search):
        _paging(cmd, 100, 500)
    mkdir = command("mkdir", "新建目录", MiDrive.create_folder)
    mkdir.add_argument("name", help="新目录名")
    upload = command("upload", "上传本地文件", MiDrive.upload)
    upload.add_argument("local_path", type=Path, help="本地文件路径")
    upload.add_argument("--name", help="云盘文件名，默认使用本地文件名")
    for cmd in (mkdir, upload):
        cmd.add_argument("--parent", dest="parent_id", default="0", help="父目录 ID 或绝对路径")
    info = command("info", "查询文件或目录详情", MiDrive.get_info)
    rename = command("rename", "重命名文件或目录", MiDrive.rename)
    move = command("mv", "移动到目标目录", MiDrive.move)
    copy = command("cp", "复制到目标目录", MiDrive.copy)
    trash = command("trash", "将文件移入回收站，或移除空目录", MiDrive.trash)
    download = command("download", "下载文件，不覆盖已有文件", MiDrive.download)
    for cmd in (info, rename, move, copy, trash, download):
        cmd.add_argument("file_id", help="云盘 ID 或绝对路径")
    rename.add_argument("new_name", help="新名称")
    for cmd in (move, copy):
        cmd.add_argument("parent_id", help="目标目录 ID 或绝对路径")
    download.add_argument("local_path", type=Path, help="要创建的本地文件路径")
    command("trash-list", "列出回收站文件", MiDrive.list_trash).add_argument(
        "--cursor", default="", help="上一页返回的游标"
    )
    command("restore", "从回收站恢复文件", MiDrive.restore).add_argument(
        "file_id", help="回收站文件 ID"
    )


def _gallery_commands(command):
    albums = command("albums", "列出个人相册", MiGallery.list_albums)
    _paging(albums, 20, 200)
    media = command("ls", "列出照片和视频", MiGallery.list_media)
    media.add_argument("album_id", nargs="?", help="相册 ID，省略时浏览时间线")
    media.add_argument("--videos", dest="videos_only", action="store_true", help="只列出视频")
    _paging(media, 100, 200)
    command("create", "新建相册", MiGallery.create_album).add_argument("name", help="相册名")
    rename = command("rename", "重命名相册", MiGallery.rename_album)
    rename.add_argument("album_id", help="相册 ID")
    rename.add_argument("new_name", help="新相册名")
    copy = command("cp", "复制到目标相册，保留原件", MiGallery.copy)
    move = command("mv", "移出原相册并放入目标相册", MiGallery.move)
    upload = command("upload", "上传本地照片或视频", MiGallery.upload)
    upload.add_argument("local_path", type=Path, help="本地媒体文件路径")
    upload.add_argument("--album", dest="album_id", required=True, help="目标相册 ID")
    download = command("download", "下载原件，不覆盖已有文件", MiGallery.download)
    trash = command("trash", "将照片或视频移入云相册回收站", MiGallery.trash)
    listing = command("trash-list", "列出云相册回收站中的照片和视频", MiGallery.list_trash)
    listing.add_argument("--cursor", default="0", help="上一页返回的游标")
    listing.add_argument("--limit", type=int, default=50, help="每页条数，1 到 50")
    restore = command("restore", "从回收站恢复照片或视频", MiGallery.restore)
    for cmd in (copy, move, download, trash, restore):
        cmd.add_argument("media_id", help="照片或视频 ID")
    for cmd in (copy, move):
        cmd.add_argument("album_id", help="目标相册 ID")
    download.add_argument("local_path", type=Path, help="要创建的本地文件路径")
    download.add_argument("--sha1", help="按 ls 返回的 SHA-1 校验原件")


def _run(argv, client, add_commands) -> int:
    parser = argparse.ArgumentParser(
        prog=client._command, description=f"小米{client._service}客户端"
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help_text, action=None):
        cmd = commands.add_parser(name, help=help_text, description=help_text)
        cmd.set_defaults(action=action)
        cmd.add_argument(
            "-p",
            "--auth-path",
            "--auth_path",
            type=Path,
            help="认证文件或已有目录，默认为 ~/.config/midrive/auth.json",
        )
        return cmd

    command("login", "扫码登录或复用已有会话")
    command("status", "检查登录状态，必要时自动续期")
    add_commands(command)
    args = vars(parser.parse_args(argv))
    api = client(args.pop("auth_path"))
    name = args.pop("command")
    action = args.pop("action")

    try:
        if action:
            result = action(api, **args)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if name == "login":
            api.login()
        elif not api.available:
            print(f"未登录或会话已失效，请运行 {parser.prog} login。", file=sys.stderr)
            return 1
    except (LoginError, APIError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("操作已取消。", file=sys.stderr)
        return 130
    print(f"已登录小米{api._service}。认证文件：{api.auth_data_path}")
    return 0


def cli(argv: list[str] | None = None) -> int:
    return _run(argv, MiDrive, _drive_commands)


def gallery_cli(argv: list[str] | None = None) -> int:
    return _run(argv, MiGallery, _gallery_commands)


if __name__ == "__main__":
    sys.exit(cli())
