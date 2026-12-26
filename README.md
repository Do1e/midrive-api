# midrive-api

`midrive-api` 是非官方的[小米云服务](https://i.mi.com/)客户端，支持 Python 3.10 及以上的 Python 3 版本。运行 `pip install midrive-api` 即可安装两个命令和对应的 Python API：

| 服务 | 命令 | Python API |
| --- | --- | --- |
| [云相册](#云相册) | `migallery` | `from midrive import MiGallery` |
| [云盘](#云盘) | `midrive` | `from midrive import MiDrive` |

## 扫码登录

两个命令共用登录状态。在仓库根目录执行 `uv run midrive login` 或：

```bash
uv run migallery login
```

在手机上打开「设置 → 小米账号」，扫描终端中的二维码并确认登录。终端显示异常时，可以打开命令输出的二维码图片链接。二维码过期后重新执行登录命令。

```bash
uv run midrive status
```

两个命令的 `status` 都在线检查会话。退出码 `0` 表示已登录，`1` 表示需要扫码，`2` 表示请求或认证文件出错。`login` 和 `status` 会先复用有效会话，在小米云服务拒绝短期会话时尝试续期。只有 `login` 会发起扫码。

### 凭据安全

Python API 和命令行默认共用 `~/.config/midrive/auth.json`。凭据包含小米账号长期令牌 `passToken`，以明文保存在本机。程序仅在小米云服务验证成功后替换文件，在 POSIX 系统上设置权限为 `0600`。请勿分享认证文件、二维码或其链接。

每个子命令都可以使用 `-p` 指定认证文件或已有目录。认证文件损坏时，先将它移到安全位置，再重新登录。

## Agent Skill

[`midrive` Skill](https://github.com/Do1e/midrive-api/blob/HEAD/skills/SKILL.md) 让 AI 助手通过 `uvx --from midrive-api midrive` 管理小米云盘，通过 `uvx --from midrive-api migallery` 管理小米云相册。
两个命令都由 PyPI 的 `midrive-api` 包提供。安装 [uv](https://docs.astral.sh/uv/) 和 [Node.js](https://nodejs.org/) 后，在要使用助手的项目目录执行：

```bash
npx skills add Do1e/midrive-api --skill midrive
```

按提示选择助手。加 `-g` 可安装到用户目录，供所有项目使用。首次使用前，请在自己的终端[扫码登录](#扫码登录)：

```bash
uvx --from midrive-api midrive login
```

登录后可以直接说「查一下小米云盘还剩多少空间」或「列出小米云相册里最近的 10 个视频」。需要重新扫码时，助手会提示你在终端登录。

## 云相册

先用 `albums` 查相册 ID，再用 `ls` 查照片或视频的媒体 ID。省略相册 ID 时，`ls` 显示时间线。

```bash
uv run migallery albums
uv run migallery ls --limit 10
uv run migallery ls 1 --page 2 --limit 20
uv run migallery ls --videos
```

| 命令（省略 `uv run migallery`） | Python 方法 | 功能 |
| --- | --- | --- |
| `albums` | `list_albums` | 列出个人相册，默认每页 20 个 |
| `ls [相册ID] [--videos]` | `list_media` | 列出照片和视频，默认每页 100 条。`--videos` 只列出视频 |
| `create 名称` | `create_album` | 创建相册，返回 `id` 和 `name` |
| `rename 相册ID 新名称` | `rename_album` | 重命名自建相册 |
| `cp 媒体ID 目标相册ID` | `copy` | 将照片或视频复制到目标相册，保留原件 |
| `mv 媒体ID 目标相册ID` | `move` | 将照片或视频移出原相册，放入目标相册 |
| `upload 本地文件 --album 相册ID` | `upload` | 上传照片或视频到指定相册，返回媒体记录 |
| `download 媒体ID 本地文件 [--sha1 摘要]` | `download` | 下载原件到新文件，返回 `id`、`size` 和 `sha1` |
| `trash 媒体ID` | `trash` | 将一张照片或一个视频移入云相册回收站 |
| `trash-list [--cursor 游标] [--limit 条数]` | `list_trash` | 按删除记录分页列出回收站内容 |
| `restore 媒体ID` | `restore` | 查找并恢复回收站中的照片或视频 |

`albums` 和 `ls` 返回 JSON。`records` 是当前页，`hasMore` 指示是否还有下一页。`--page` 从 1 开始，`--limit` 可取 1 到 200。所有 ID 都是字符串。照片和视频的 `albumId` 指向所在相册。

```python
from midrive import MiGallery

gallery = MiGallery()
gallery.login()
for album in gallery.list_albums()["records"]:
    print(album["id"], album["name"])

for item in gallery.list_media("1", limit=10)["records"]:
    print(item["id"], item["name"], item["type"])
```

### 上传、下载与回收站

以下命令会修改云端数据。请把 `123` 换成目标相册 ID，把 `456` 换成上传结果中的媒体 ID。移动或复制后，请使用返回的 `id` 操作目标相册中的媒体。

```bash
uv run migallery upload ./照片.jpg --album 123
uv run migallery download 456 ./下载的照片.jpg
uv run migallery trash 456
uv run migallery trash-list --limit 10
uv run migallery restore 456
```

对应的 Python 调用：

```python
media = gallery.upload("照片.jpg", album_id="123")
gallery.download(media["id"], "下载的照片.jpg", sha1=media["sha1"])
gallery.trash(media["id"])
page = gallery.list_trash(limit=10)
if page["hasMore"]:
    page = gallery.list_trash(cursor=page["cursor"], limit=10)
gallery.restore(media["id"])
```

- 上传按文件扩展名识别媒体类型。图片须小于 100 MiB，视频须小于 4 GiB。文件不能为空。上传支持 4 MiB 分块和秒传。同一相册已有相同内容时，小米可能返回已有媒体的 ID。
- 下载时指定本地文件名。程序会检查响应大小，不覆盖已有文件。传入 `ls` 返回的 `sha1` 可以在保存前校验内容。目标目录须已存在并支持硬链接。
- `trash-list` 默认每页 50 条，`--limit` 可取 1 到 50。`hasMore` 为 `true` 时，将 `cursor` 传给下一次查询。`restore` 只需要媒体 ID，客户端会逐页查找对应的删除记录。
- `trash` 只接受媒体 ID。请先确认目标，操作可能同步至其他设备。客户端不提供永久删除或清空回收站的命令。

当前支持个人相册。共享相册和私密相册内容不在此命令的范围内。创建和重命名时，请遵守小米网页端的名称限制（最多 20 个 UTF-16 代码单元）。写入超时后请先检查云端结果，再决定是否重试。

## 云盘

在仓库中用 `uv run midrive` 运行。文件操作返回 JSON。云盘路径以 `/` 开头，也可以用 `ls` 或 `search` 返回的 `id`。根目录是 `/` 或 `0`。文件 ID 按字符串处理。

```bash
uv run midrive quota
uv run midrive ls / --page 1 --limit 20
uv run midrive search 报告
uv run midrive info "/工作/报告.pdf"
```

上传和下载示例：

```bash
uv run midrive mkdir 工作
uv run midrive upload ./报告.pdf --parent /工作
uv run midrive download /工作/报告.pdf ./下载的报告.pdf
```

刚创建或重命名的项目可能稍后才出现在目录列表中。自动化脚本可以直接使用返回的 ID。

| 命令（省略 `uv run midrive`） | Python 方法 | 功能 |
| --- | --- | --- |
| `quota` | `quota` | 查询云空间总量、已用和剩余字节数 |
| `ls [目录]` | `list_files` | 列出目录，默认根目录 |
| `search 关键词` | `search` | 在整个云盘搜索文件和目录名 |
| `info 项目` | `get_info` | 查询元数据，不返回签名下载地址 |
| `mkdir 名称 [--parent 目录]` | `create_folder` | 创建目录，已有同名目录时返回该目录 |
| `rename 项目 新名称` | `rename` | 重命名文件或目录 |
| `mv 项目 目标目录` | `move` | 移动到目标目录 |
| `cp 项目 目标目录` | `copy` | 在云端复制 |
| `upload 本地文件 [--parent 目录] [--name 名称]` | `upload` | 上传，默认保留本地文件名 |
| `download 文件 本地文件` | `download` | 下载到指定的新文件 |
| `trash 项目` | `trash` | 将文件移入回收站，或移除空目录 |
| `trash-list [--cursor 游标]` | `list_trash` | 分页浏览回收站 |
| `restore 文件ID` | `restore` | 按回收站中的 ID 恢复文件 |

- `ls` 和 `search` 使用 `--page` 和 `--limit` 分页，默认第 1 页、每页 100 条，上限 500 条。结果中的 `records` 是当前页，`hasMore` 指示是否还有下一页。回收站使用上一页的 `cursor` 翻页。
- 上传支持 4 MiB 分块和秒传。云盘不接受空文件。下载时校验文件大小和 SHA-1，成功后用硬链接创建目标文件。目标目录须已存在并支持硬链接，已有文件不会被覆盖。
- 移动、上传和恢复遇到同名文件时，云盘可能自动改名。复制返回的 `sourceId` 是源 ID。用 `ls` 查看副本的 ID。
- `trash` 会拒绝根目录和检测到的非空目录。空目录移除后不能单独恢复。没有永久删除或清空回收站的命令。
- 遇到写入超时，先检查结果再决定是否重试。只有在服务明确拒绝会话时，客户端才会尝试续期并重发一次请求。

## Python API 与错误处理

在其他 uv 项目中执行 `uv add midrive-api`。如需使用本地源码，执行 `uv add /path/to/midrive-api`，将路径替换为此仓库的实际路径。

```python
from midrive import MiDrive

drive = MiDrive()
drive.login()  # 需要时显示二维码并等待手机确认
print(drive.quota())

page = 1
while True:
    result = drive.list_files("/", page=page)
    for item in result["records"]:
        print(item["id"], item["name"])
    if not result["hasMore"]:
        break
    page += 1
```

`drive.available` 在线检查会话。自定义登录界面时调用 `drive.start_login()`。返回 `None` 表示会话有效。否则，向用户展示返回对象 `qr` 的 `qr_url` 图片，并调用 `drive.wait_for_login(qr)` 等待确认。

`MiGallery` 和 `MiDrive` 支持相同的登录方法和 `auth_data_path` 构造参数。登录或续期失败时捕获 `midrive.LoginError`。云盘或相册操作失败时捕获 `midrive.APIError`，通过 `exc.code` 读取小米业务错误码。本地文件读写可能抛出 `OSError`。

## 致谢

* [Guyuepp/xiaomi-drive-go](https://github.com/Guyuepp/xiaomi-drive-go)
* [XiaomiAlbumSyncer](https://github.com/Coooolfan/XiaomiAlbumSyncer)

## 开源许可

本项目采用 [GPL-3.0](LICENSE) 开源许可证。

**请注意：GPL-3.0 是具有“强传染性”的开源许可证。**  
如果您在您的项目中使用、修改或分发本项目的代码（包括作为库依赖），您的整个项目也**必须**以 GPL-3.0 或兼容许可证开源发布。

## 免责声明

* 本项目仅供学习交流使用，不得用于商业用途，如有侵权请联系删除
* 用户使用本项目所产生的任何后果，需自行承担风险
* 开发者不对使用本项目产生的任何直接或间接损失负责
