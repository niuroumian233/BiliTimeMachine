# Bili时光机 v1.1.0 · Windows 开发交接

本项目使用 GitHub 私有仓库在 Mac 和 Windows 之间同步源码。公开发布仍暂停。请将虚拟环境、个人缓存、数据库和 B 站登录态保留在本机。

## 在 Windows 上开始

1. 使用有仓库访问权限的 GitHub 账号，将仓库克隆到 Windows 本机可写的短路径，在 Codex 中打开直接包含 app.py 和本文件的目录。建议使用原生 Windows 和 PowerShell。
2. 以下命令在项目根目录执行，假定已安装 Python 3.12 x64 及 py 启动器。创建环境后无需激活。若已安装其他兼容的 Python，可改用该解释器。

```powershell
$env:PYTHONUTF8 = "1"
py -3.12 -m venv .venv-win
.\.venv-win\Scripts\python.exe -m pip install -r requirements.txt
.\.venv-win\Scripts\python.exe -m unittest discover -s tests -v
```

3. Windows 源码模式还需要 Node.js 22.12+ 和 npm。首次双击「启动Bili时光机.cmd」会安装锁定的 Electron 依赖。如存在本地构建，启动和停止脚本会优先使用 `dist\BiliTimeMachine\BiliTimeMachine.exe`。需要测试最新源码时，先退出并移走旧构建。保留 `launcher.py --headless` 供仅调试本机服务使用。
4. 新电脑的 B 站会话、订阅、用户配置和本机数据库独立。先用演示和临时数据测试。登录相关功能另行扫码，避免输出 Cookie。若本机已有同名服务，先确认正在运行的版本和路径。

## 构建 Windows 独立程序

在仓库根目录、完成上述 Python 依赖安装后执行。先移走之前的 `build\service` 和 `dist\BiliTimeMachine`。整个构建目录仅供本地使用，禁止提交二进制包、缓存和用户数据。

```powershell
.\.venv-win\Scripts\python.exe -m pip install pyinstaller==6.22.3
npm.cmd --prefix windows ci --no-audit --no-fund
node --test windows/settings.test.js tests/metrics.test.js
.\.venv-win\Scripts\python.exe windows/build.py
```

默认构建由 npm 锁定的 Electron 模块获取运行包。也可给 `windows/build.py` 传入对应版本 win32-x64 ZIP 路径，脚本会按该模块内的 SHA-256 校验后解压。应用目录自带 FFmpeg、Python 服务、界面和演示文件，使用原本的 127.0.0.1:17861。桌面入口在 `windows/main.js`，启动项与托盘状态由 `windows/settings.js` 管理。桌面静默模式参数为 `--silent-start`，退出为 `--stop`。本机仅调试服务的参数 `--headless` 不适用于桌面程序。更新源码后需重新构建。

## 当前状态和优先事项

- Mac 端从源码包解压后通过 103 项自动化测试，另用两套本机数据库和临时 exFAT 映像验证卸载、重新挂载、接管写入、计划传递。Windows 10 x64（19045）使用 Python 3.12.5，在 UTF-8 和 CP936 下各通过 107 项。详见 [Windows 实测记录](docs/windows-compatibility.md)。
- 下一步在 macOS 复跑修改后的测试（其中 2 项仅在 Windows 运行），在 Windows 11 验证启停和系统集成。Windows 10 仍需核对独立程序登录后自启、实际扫码和在线归档。请勿将真实凭据写入测试或日志。
- 用可丢弃的缓存库验证中文路径、盘符变化、同盘符换盘、只读副库、任务暂停及恢复、迁移校验与回收站，避免操作唯一副本。验证播放器、弹幕热力图、历史评论和离线链接。保留 macOS 功能。
- 详细说明见 README.md、docs/guide.md、docs/windows-compatibility.md。后者下半部分为 1.0.0 的历史问题，请以当前代码和实测为准。

## 缓存库统计

`/api/catalog` 返回缓存时的六项统计和最近一次视频信息，省略完整历史。`static/metrics.js` 负责统计取值、比值和双向排序。Windows 桌面版使用临时库验证了默认时间倒序、比值排序、无效值置底、详情与多选，以及 1240 和 560 像素宽度下的显示。

## 首页运行状态

归档概览顶端显示已保存的监测目标、扫描时间和主副库路径。配置中的 `last_scan` 单独记录手动扫描和自动扫描的结束时间，`last` 仍用于追踪最近任务。旧配置若最后一次执行了资料更新，会尝试从当前收藏夹的扫描记录恢复时间。Windows 10 上 112 项测试通过，另用模拟账号和目录验证了桌面及窄屏显示。

## 手动扫描范围

选择目标收藏夹后，点击「立即扫描」会询问本次是否包含历史收藏。确认时在同一个请求中提交本次范围和可选的待保存设置，避免自动扫描抢先开始。未传本次范围的旧客户端和定时任务仍使用已保存的配置。历史扫描沿用原有的 BV 去重、排除和失败重试规则。回归用例见 `tests/test_features.py`。

## 关键约定和源码入口

- app.py 和 launcher.py 负责本地服务与启动。static/ 是管理界面与播放器。bili.py、archive.py、replies.py 和 danmaku.py 负责请求、缓存、历史内容和播放。
- monitor.py、updates.py、subscriptions.py 管理收藏夹扫描、定时任务、UP 主单独评论计划。storage.py、portable.py、locations.py、volumes.py 管理缓存库身份、进度、位置与挂载。migration.py 和 removal.py 处理迁移及删除。
- 本机应用数据保存在 %LOCALAPPDATA%\BiliTimeMachine，默认视频目录为 %USERPROFILE%\Videos\BiliTimeMachine。数据库始终与缓存库分开。新副库默认只读，接管后才可写。移除缓存库与删除视频是两种操作。离线暂停且不消耗更新次数，恢复默认合并补更新，按首次缓存时间继续排期。
- 默认编码顺序 AV1、HEVC、AVC，XML 和 ASS 默认开启。保留历史评论。新目录名使用 BV号_标题，去除首尾空白并压缩连续空白，标题最多 60 字符。Windows 禁用字符逐个换成下划线。保留数据库中的完整标题和旧目录。
- 改动后复跑测试，写下新增功能、已知问题和下一步。在另一台电脑开始工作前，确认上次修改已提交并推送。在没有本地未提交更改的情况下，使用 `git pull --ff-only` 同步。若分支已经分叉，先核对双方改动。
