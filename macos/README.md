# Bili时光机 · macOS 独立版

[下载 macOS arm64 安装镜像](https://github.com/niuroumian233/BiliTimeMachine/releases/download/v1.2.0/BiliTimeMachine-v1.2.0-macOS-arm64.dmg) · [发布说明与校验文件](https://github.com/niuroumian233/BiliTimeMachine/releases/tag/v1.2.0)

适用于 Apple Silicon（M 系列），构建目标为 macOS 13 或以上。使用 AppKit 和系统 WebKit，内置 Python 本地服务、FFmpeg 和文件夹选择器。安装后无需另装 Python、开发工具或浏览器。

## 安装与使用

1. 如果正在运行旧源码版，等待扫描结束，双击原目录中的「停止Bili时光机.command」。程序独占本机端口 17861。
2. 下载带有 **macOS-arm64** 的 DMG，将 **Bili时光机.app** 拖到 **Applications（应用程序）**，推出磁盘映像，从「应用程序」打开。
3. 首次使用时扫码登录。原用户在同一 macOS 账号下沿用本地设置、归档数据库和缓存路径。macOS 可能再次提示授权访问登录钥匙串。请检查请求来源。
4. 关闭窗口后，自动监测仍在后台运行。v1.1.1 点击程序坞图标恢复窗口。v1.2.0 可从屏幕顶部的归档盒图标恢复。按 **⌘Q** 退出应用和后台服务。若有任务正在执行，先等任务结束或停止本次扫描。

本版使用本地临时签名（ad hoc），没有 Apple Developer ID 签名或 Apple 公证。macOS 可能阻止首次打开。请从本项目发布页下载并核对 SHA-256。若不确定文件来源，请勿运行。Intel Mac 可参考[源码启动方法](../README.md#从源码运行)。

## 启动与菜单栏（v1.2.0 起）

在独立版主窗口的 **归档概览 → 启动与菜单栏** 中调整下列选项。改动会立即保存在本机，普通浏览器中不显示此面板。

- **登录 Mac 后静默启动** 默认关闭。开启后，下次登录 macOS 时会启动后台服务并显示菜单栏图标，不弹出主窗口。若系统要求批准，点击 **在系统设置中查看登录项**，允许 Bili时光机后再返回。自动扫描还需要有效的 B 站登录、已保存的监测目标和可写的主库。
- **关闭窗口后隐藏程序坞图标** 默认开启。关闭窗口会暂停视频播放，后台任务继续。如需始终在程序坞保留图标，请关闭此选项。

左键或右键点按屏幕顶部的归档盒图标。菜单打开时每秒刷新监测状态、下载速度和下次扫描时间。

| 菜单操作 | 效果 |
| --- | --- |
| 立即扫描 | 使用已保存的目标。监测收藏夹时，可选择仅下载新增或包含历史收藏，本次选择不会改变自动扫描范围。 |
| 暂停监测 / 恢复监测 | 暂停后续自动扫描。当前任务和独立的定期更新计划继续。恢复后按已设间隔安排下一次扫描。 |
| 打开缓存库 / 打开主窗口 | 显示对应界面并恢复程序坞图标。 |
| 退出 Bili时光机 | 退出应用及本地服务。不会取消下次登录时的静默启动设置。 |

## 在 Apple Silicon Mac 上构建

构建需要 Apple 命令行开发者工具、Git 和带有共享库的 Python。建议使用原版 CPython 3.14。下列命令在仓库根目录运行。构建脚本只复制 Git 已跟踪的演示文件及网页资源，不读取用户数据库。

```sh
python3.14 -m venv build/env314
build/env314/bin/python -m pip install --no-binary=imageio-ffmpeg -r requirements.txt pyinstaller==6.22.3
build/env314/bin/python macos/build.py
```

生成的 DMG 和 SHA-256 校验文件在 `dist/`。脚本采用 ad hoc 签名，构建同版本会替换该版本的本地镜像。默认构建会运行 [ffmpeg.sh](ffmpeg.sh)，从 FFmpeg 官网下载并校验 7.1.2 源码，构建仅处理本地 MP4 封装的独立工具。版本对应的原始源码压缩包也随发行版提供。第三方许可证位于应用包的 `Contents/Resources/Licenses`。

## 安装包自测

安装到「应用程序」后，可在终端运行以下命令。自测使用临时用户数据、临时端口和仓库演示视频，不会访问已有归档或登录态。检查合并、首页、统计选项、视频播放、弹幕和分 P 切换后自动退出。

```sh
"/Applications/Bili时光机.app/Contents/MacOS/BiliTimeMachine" --self-test
```

在项目根目录运行 `python3 macos/tests/menu.py`，可以用临时本地服务测试菜单状态与扫描操作。两项测试均不修改系统登录项。
