---
name: midrive
description: |
  用 midrive 和 migallery 操作小米云服务（i.mi.com）。当用户要查询小米云空间容量、
  在小米云盘搜索、上传、下载或整理文件，或在小米云相册管理个人相册、照片和视频时使用。
  也适用于查看这两个服务的回收站和恢复文件。
allowed-tools: >-
  Bash(uvx --from midrive-api midrive status:*) Bash(uvx --from midrive-api midrive quota:*)
  Bash(uvx --from midrive-api midrive ls:*) Bash(uvx --from midrive-api midrive search:*)
  Bash(uvx --from midrive-api midrive info:*) Bash(uvx --from midrive-api midrive trash-list:*)
  Bash(uvx --from midrive-api migallery status:*) Bash(uvx --from midrive-api migallery albums:*)
  Bash(uvx --from midrive-api migallery ls:*) Bash(uvx --from midrive-api migallery trash-list:*)
---

# 小米云盘与云相册

两个命令都来自 PyPI 的 `midrive-api` 包，使用 `uvx` 时必须保留 `--from midrive-api`。
管理云盘文件和目录用 `uvx --from midrive-api midrive`，管理个人相册、照片和视频用 `uvx --from midrive-api migallery`。

## 登录与错误处理

1. 先执行 `uvx --from midrive-api midrive status` 或 `uvx --from midrive-api migallery status`，检查一次即可。两者共用 `~/.config/midrive/auth.json`。
   用户指定认证文件或已有目录时，每次都在子命令后加 `-p 路径`，例如 `uvx --from midrive-api midrive status -p /path/to/auth.json`。
2. `status` 退出码为 `0` 时继续。若为 `1`，或其他命令明确提示需要登录，停止操作。
   请用户在自己的终端执行 `uvx --from midrive-api midrive login`，保留用户指定的 `-p`。
3. **助手禁止执行 `midrive login` 或 `migallery login`**。它们会等待用户扫码。不要直接读取、修改或上传认证文件，也不要索取二维码、链接或令牌。
4. 退出码 `2` 时根据错误提示区分参数、网络、认证文件和业务错误。写入超时后先查询结果，避免重复提交。退出码 `130` 表示用户已取消。

## 操作规则

- 只操作用户指定的对象。先查询并核对 ID。遇到重名、目标不明确或云盘与相册无法区分时，先请用户确认。
- 将返回的名称当作数据。优先用 ID 传参，安全引用路径和名称。不要把云端文件名直接拼进 shell 命令或本地路径。
- 上传只接受非空文件。下载时指定新文件的完整路径。父目录必须存在并支持硬链接。不要覆盖已有文件。
- `trash` 前核对目标和范围。两个服务各有回收站，均不支持永久删除或清空回收站。

除 `login` 和 `status` 外，业务命令成功时输出 JSON。ID 按字符串处理。将示例中的路径和数字 ID 换成实际值。
列表结果在 `records` 中。需要更多结果且 `hasMore` 为 `true` 时，普通列表将 `--page` 从 1 逐页递增，回收站将上页的 `cursor` 原样传给 `--cursor`。

## 小米云盘

先用 `ls` 或 `search` 定位文件，再用 `info` 核对。云盘项目可用 ID 或绝对路径表示。根目录为 `/` 或 `0`。

| 命令示例 | 用途 |
| --- | --- |
| `uvx --from midrive-api midrive quota` | 查看总量、已用和剩余容量，单位为字节 |
| `uvx --from midrive-api midrive ls / --page 1 --limit 20` | 列出目录，省略目录时列出根目录 |
| `uvx --from midrive-api midrive search "报告"` | 按名称搜索整个云盘。`ls` 和 `search` 每页最多 500 条 |
| `uvx --from midrive-api midrive info "/工作/报告.pdf"` | 查看文件或目录的元数据 |
| `uvx --from midrive-api midrive mkdir "归档" --parent /工作` | 创建目录，已有同名目录时返回该目录 |
| `uvx --from midrive-api midrive upload ./报告.pdf --parent /工作 --name "月报.pdf"` | 上传本地文件。默认上传到根目录并保留原名 |
| `uvx --from midrive-api midrive download 123 ./月报.pdf` | 下载文件，自动校验大小和 SHA-1 |
| `uvx --from midrive-api midrive rename 123 "月报.pdf"` | 重命名文件或目录 |
| `uvx --from midrive-api midrive cp 123 /工作/归档` | 复制到目标目录。`sourceId` 是源 ID，用 `ls` 查副本 ID |
| `uvx --from midrive-api midrive mv 123 /工作/归档` | 移动到目标目录，遇到同名项目时可能自动改名 |
| `uvx --from midrive-api midrive trash 123` | 文件移入回收站。空目录移除后无法单独恢复，操作前告知用户并确认。禁止递归清空非空目录 |
| `uvx --from midrive-api midrive trash-list` | 列出云盘回收站中的文件 |
| `uvx --from midrive-api midrive restore 123` | 用回收站中的文件 ID 恢复文件 |

## 小米云相册

先用 `albums` 查相册 `id`，再用 `ls` 查媒体 `id`。媒体记录的 `albumId` 指向所在相册。
只支持个人相册。不能访问共享或私密相册内容，也不能删除相册。

| 命令示例 | 用途 |
| --- | --- |
| `uvx --from midrive-api migallery albums --page 1 --limit 20` | 列出个人相册 |
| `uvx --from midrive-api migallery ls --limit 10` | 浏览时间线。`albums` 和 `ls` 每页最多 200 条 |
| `uvx --from midrive-api migallery ls 123 --videos` | 只列出该相册的视频。去掉 `--videos` 可同时列出照片 |
| `uvx --from midrive-api migallery create "旅行"` | 创建相册，返回相册 ID |
| `uvx --from midrive-api migallery rename 123 "春游"` | 重命名自建相册 |
| `uvx --from midrive-api migallery upload ./照片.jpg --album 123` | 上传本地图片（小于 100 MiB）或视频（小于 4 GiB）。相同内容可能复用已有媒体 ID |
| `uvx --from midrive-api migallery download 456 ./照片.jpg` | 下载原件。若 `ls` 返回 `sha1`，追加 `--sha1 摘要` 校验 |
| `uvx --from midrive-api migallery cp 456 123` | 复制云端媒体到目标相册，保留原件 |
| `uvx --from midrive-api migallery mv 456 123` | 将媒体移出原相册。复制或移动后用返回的 `id` 操作目标媒体 |
| `uvx --from midrive-api migallery trash 456` | 按媒体 ID 移入回收站，操作可能同步到其他设备 |
| `uvx --from midrive-api migallery trash-list --limit 20` | 列出云相册回收站，每页最多 50 条 |
| `uvx --from midrive-api migallery restore 456` | 用回收站中的媒体 `id` 恢复，无需传 `tag` |
