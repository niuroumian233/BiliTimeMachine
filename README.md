<div align="center">
  <img src="static/mark.svg" width="72" alt="Bili时光机图标">
  <h1>Bili时光机</h1>
  <a href="https://niuroumian233.github.io/BiliTimeMachine/BiliTimeMachine-30s.mp4">
    <img src="docs/images/intro.jpg" width="100%" alt="点击播放 30 秒介绍，看看 Bili时光机如何保存视频、弹幕、评论配图和 @ 记录">
  </a>
  <p><a href="https://niuroumian233.github.io/BiliTimeMachine/BiliTimeMachine-30s.mp4"><strong>▶ 在线播放 30 秒宣传片</strong></a> · <a href="https://github.com/niuroumian233/BiliTimeMachine/releases/download/v1.2.0/BiliTimeMachine-30s.mp4">下载 MP4</a></p>
  <p><strong>自动归档 B 站收藏和 UP 主新投稿，把视频、弹幕和评论一起留在本地。</strong></p>
  <p>macOS arm64 · Windows x64 · FFmpeg 原码流合并 · SQLite</p>
  <p><a href="#快速开始">快速开始</a> · <a href="#功能一览">功能一览</a> · <a href="#离线播放">离线播放</a> · <a href="docs/guide.md">使用手册</a></p>
</div>

把视频加入选中的收藏夹，Bili时光机会在下一轮扫描时自动下载。想回看某一幕，可以拖动进度条找弹幕最密集的片段，也可以点评论里的蓝色时间跳回视频。断网后，视频、简介和已保存的讨论仍能一起打开。

![Bili时光机控制台，展示下载速度、多个目标收藏夹和清晰度、编码、弹幕设置](docs/images/dashboard.jpg)

## 下载独立版

| 系统 | 下载安装包 | 使用方法 |
| --- | --- | --- |
| macOS 13+ · Apple Silicon（M 系列） | [v1.2.1 · macOS arm64 · DMG](https://github.com/niuroumian233/BiliTimeMachine/releases/download/v1.2.1/BiliTimeMachine-v1.2.1-macOS-arm64.dmg) | 将应用拖入「应用程序」，详见 [macOS 安装说明](macos/README.md) · [更新说明与校验文件](https://github.com/niuroumian233/BiliTimeMachine/releases/tag/v1.2.1) |
| Windows x64 | [v1.2.0 · Windows x64 · ZIP](https://github.com/niuroumian233/BiliTimeMachine/releases/download/v1.2.0/BiliTimeMachine-v1.2.0-Windows-x64.zip) | 完整解压，双击 BiliTimeMachine.exe · [更新说明与校验文件](https://github.com/niuroumian233/BiliTimeMachine/releases/tag/v1.2.0) |

两个独立版均内置本地服务和 FFmpeg。macOS 版使用 ad hoc 签名，未经 Apple 公证，首次打开可能受系统限制。Windows 版未签名。请在 [Releases](https://github.com/niuroumian233/BiliTimeMachine/releases) 核对对应版本的 SHA-256。GitHub 自动生成的 Source code 压缩包供源码开发使用。

## 快速开始

**先试试播放器。** 在本页点击 **Code → Download ZIP**，解压后用浏览器打开 `demo/index.html`。无需登录或安装依赖。试着点击评论中的 **00:11** 看飞鸟掠过太阳，再切换到第二个分 P 查看 ASS 弹幕。

**移动硬盘归档。** 在「管理路径」中添加副库，默认只读。需要继续更新时选择「接管写入」。临时拔盘将暂停更新，插回后默认合并补做错过的节点。参见[移动硬盘与更新进度](docs/guide.md#移动硬盘与更新进度)。

**Windows 桌面版** 直接双击 `dist\BiliTimeMachine\BiliTimeMachine.exe`，同目录的运行组件请一起保留。已打包版本自带界面、Python 和 FFmpeg，无需另装浏览器或开发环境。**归档概览 → 启动与托盘** 中的开机自动静默启动和最小化到托盘默认开启。源码仓库不含二进制包，构建方法见 [Windows 开发交接](WINDOWS-HANDOFF.md)。已实测 Windows 10 x64，Windows 11 待验证。

**macOS 独立版** 从「应用程序」启动。若原先使用源码版，请先双击旧目录中的 **停止Bili时光机.command** 退出原服务。旧版扫码后提示无法保存登录信息时，请升级到 v1.2.1 后重新扫码，无需重置钥匙串。

1. 在应用内打开归档概览。点击 **扫码登录 B 站**，用哔哩哔哩 App 确认。
2. 勾选一个或多个 **目标收藏夹**，或点击 **添加 UP 主**，输入 UID 或空间链接。选择保存位置、缓存范围和扫描周期。
3. 开启 **自动扫描**，点击 **保存设置**。首次扫描完成后，收藏一个有权保存的短视频，点击 **立即扫描** 就能检查下载效果。
4. 打开 **缓存库**，双击封面播放。点击视频标题或 UP 主名字可回到 B 站原页面。

> **第一次扫描没有下载？** 「仅下载新增」首次扫描会先记下已有视频。想补齐以前的收藏，点击「立即扫描」并选「包含历史收藏」。缓存库已有的视频会自动跳过，本次选择不改变自动扫描范围。UP 主订阅只跟踪首次扫描之后的新投稿，不会改变 B 站账号的关注列表。

macOS 独立版关闭窗口后继续在后台运行。按 **⌘Q** 退出。v1.1.1 可点击程序坞图标恢复窗口，重启后需手动打开。v1.2.0 起支持[登录时静默启动和菜单栏控制](macos/README.md)，可在「归档概览 → 启动与菜单栏」设置。

控制台左上角的 **检查更新** 可手动查询 GitHub 最新正式版。点击旁边的 **GitHub** 按钮，可在系统浏览器中打开[项目主页](https://github.com/niuroumian233/BiliTimeMachine)。不同系统的安装包可能分开发版，下载前请核对系统和架构。详见[升级步骤](docs/guide.md#检查更新与升级)。

## 功能一览

| 功能 | 具体用法 |
| --- | --- |
| 收藏夹与 UP 主 | 一次监控多个来源，默认每 30 分钟扫描一次，相同 BV 号只归档一份 |
| 视频与封面 | 下载普通投稿的全部分 P 和原封面。按清晰度、编码、码率选流，默认优先 AV1 → HEVC → AVC |
| 下载进度 | 显示当前分 P、已下载大小、当前速度、平均速度和总大小。FFmpeg 合并原始音视频流，不重编码 |
| 弹幕 | 原始 XML 和 ASS 字幕默认同时开启，可单独关闭。离线播放支持热力图、字号、透明度、显示区域和时间偏移 |
| 评论区 | 保存可见评论、楼中楼、UID、头像、粉丝牌、表情和配图。识别可跳转时间、视频链接和能匹配到 UID 的 @ 提及 |
| 定期更新 | 分别设置评论、弹幕和视频统计的更新时间。可保存多个方案，也可选择是否应用到已归档视频 |
| 缓存库 | 搜索视频，多选或全选当前结果并移到 Windows 回收站或 Mac 废纸篓。识别多块硬盘上的旧缓存，可将选中的库迁移后合并或保持独立 |
| 缓存库统计 | 按缓存时间、播放量、弹幕量、评论量、收藏量、投币量、点赞量或播放量与弹幕、评论、收藏、点赞的比值排序 |
| 归档记录 | 导出 SQLite，查询上传时间、缓存时间、收藏夹关联、播放量、投币量、弹幕量及历史变化 |

## 离线播放

| 拖动进度条查看弹幕分布 | 在视频下方阅读评论和回复 |
| :---: | :---: |
| ![弹幕热力图和分 P 选择](docs/images/heatmap.jpg) | ![演示评论区和楼中楼](docs/images/comments.jpg) |

进入视频目录，直接打开 `index.html` 即可播放。复制整个目录到其他设备时，请保持文件之间的相对位置。跳转视频内的时间点可离线使用，打开 B 站用户主页和外部链接需要联网。

**快捷键**　空格 播放或暂停　·　← / → 快退或快进 5 秒　·　D 开关弹幕　·　F 全屏

### 半年后再看，评论还在吗？

Bili时光机按评论 ID 合并每次抓取的内容。曾经保存、后来没有再获取到的评论会保留，并标记为「历史留存 · 本次未获取」。接口分页和抓取上限也会造成缺失，因此这个标记不能证明评论已被删除。

默认更新节点从首次缓存时间算起，分别为 **1、2、4、6、12、24、48 小时，1 周，1 个月，6 个月，1 年和 2 年**。更新资料时无需重新下载 MP4。详见[定期更新方案](docs/guide.md#定期更新)。

## 文件保存在哪里？

Windows 默认视频目录是 `%USERPROFILE%\Videos\BiliTimeMachine`，应用数据保存在 `%LOCALAPPDATA%\BiliTimeMachine`。以下为 Mac 路径。

默认视频目录是 `~/Movies/拾藏/`，可以改到其他磁盘。每个视频有独立文件夹，标题中的连续空白会合并成一个空格，Windows 禁用字符会替换为下划线。标题部分最多取 60 个字符，原始标题保存在数据库中。以下为示例，实际文件取决于缓存选项和接口返回的内容。

```text
BV1a23456789_山湖晨光/
├── index.html          离线播放器、简介和评论
├── P001-12345.mp4      第一个分 P
├── P001-12345.xml      原始弹幕
├── P001-12345.ass      外挂弹幕字幕
├── cover.jpg           视频封面
├── comments.json       评论及回复
├── assets/             头像、表情和评论配图
├── parts.json          分 P 信息
└── shicang.json        归档信息，供重新识别
```

数据库独立存放在 `~/Library/Application Support/Shicang/`。`archive.sqlite3` 保存归档记录，`monitor.sqlite3` 保存设置、扫描记录和任务计划。备份时请同时保留数据库和视频目录。参见[迁移缓存库](docs/guide.md#迁移缓存库)与[数据库查询示例](docs/guide.md#文件和查询)。

## 账号和使用范围

- 每位使用者用自己的 B 站账号扫码登录。登录凭据保存在 macOS 登录钥匙串或 Windows 凭据管理器中。仓库随附的是原创静音演示短片和模拟评论。
- 控制台只监听 `127.0.0.1:17861`。扫描和更新时会连接 B 站相关服务。请勿将控制台开放到公网，也请勿公开个人数据库、登录凭据或含个人信息的归档。
- 仅保存有权归档的内容。可选画质、评论和弹幕受账号权限及接口返回范围限制。Bili时光机会跳过标记为试看或 DRM 保护的媒体。
- 当前按视频和分 P 顺序下载。中断后可复用已完成且通过校验的分 P，未完成的分 P 需要重新下载。浏览器对 HEVC、AV1 和 HDR 的播放支持取决于设备。

## 从源码运行

Mac 源码模式需要 Python 3.9 或更高版本。首次启动会联网安装依赖，FFmpeg 随 `imageio-ffmpeg` 提供。在项目根目录执行以下命令。如果系统缺少 `/usr/bin/python3` 或 Swift，可先通过 `xcode-select --install` 安装 Apple 命令行开发者工具。文件夹选择器依赖 Swift，也可以手动输入完整路径。

```sh
# 启动本地服务并打开控制台
zsh ./启动Bili时光机.command

# 停止服务
zsh ./停止Bili时光机.command
```

首次启动安装依赖后，可在项目根目录运行测试。测试使用临时数据库、模拟接口和随附短片，不需要个人账号。

```sh
.venv/bin/python -m unittest discover -s tests -v
```

## 参考和致谢

- [BiliFav](https://github.com/jiangwei337/BiliFav) · 收藏夹批量下载、分 P 处理、原码流合并与项目介绍结构
- [MyBiOut](https://github.com/Water-Run/MyBiOut) · 本地缓存管理、弹幕与元数据导出
- [bilibili-api-python](https://github.com/Nemo2011/bilibili-api) · Web 接口参数、评论分页和 WBI 请求格式
- [BiliLocal](https://github.com/Ayx03/BiliLocal) 和 [DanmakuPlayerLocal](https://github.com/HBSnail/DanmakuPlayerLocal) · 本地视频与弹幕同步播放
- [HTTPX](https://www.python-httpx.org/) 和 [FFmpeg](https://ffmpeg.org/) · 网络传输和音视频封装
