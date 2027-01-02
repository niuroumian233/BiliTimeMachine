# Bili时光机 · macOS 独立版

[下载 macOS arm64 安装镜像](https://github.com/niuroumian233/BiliTimeMachine/releases/download/v1.1.1/BiliTimeMachine-v1.1.1-macOS-arm64.dmg) · [发布说明与校验文件](https://github.com/niuroumian233/BiliTimeMachine/releases/tag/v1.1.1)

适用于 Apple Silicon（M 系列），构建目标为 macOS 13 或以上。使用 AppKit 和系统 WebKit，内置 Python 本地服务、FFmpeg 和文件夹选择器。安装后无需另装 Python、开发工具或浏览器。

## 安装与使用

1. 如果正在运行旧源码版，等待扫描结束，双击原目录中的「停止Bili时光机.command」。程序独占本机端口 17861。
2. 下载带有 **macOS-arm64** 的 DMG，将 **Bili时光机.app** 拖到 **Applications（应用程序）**，推出磁盘映像，从「应用程序」打开。
3. 首次使用时扫码登录。原用户在同一 macOS 账号下沿用本地设置、归档数据库和缓存路径。macOS 可能再次提示授权访问登录钥匙串。请检查请求来源。
4. 关闭窗口后，自动监测仍在后台运行。点击程序坞图标重新显示窗口。按 **⌘Q** 退出应用和后台服务。若有任务正在执行，先等任务结束或停止本次扫描。

本版使用本地临时签名（ad hoc），没有 Apple Developer ID 签名或 Apple 公证。macOS 可能阻止首次打开。请从本项目发布页下载并核对 SHA-256。若不确定文件来源，请勿运行。Intel Mac 可参考[源码启动方法](../README.md#从源码运行)。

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
