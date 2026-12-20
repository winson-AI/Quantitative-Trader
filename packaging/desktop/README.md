# QuantFlow 0.1.0 · Windows / Linux 桌面版

启动文件包含 Python、行情与研究后端、时区数据和完整网页。使用者需要系统浏览器，无需安装 Python 或 Node.js。首次同步和后续行情更新需要联网。

- **Windows x64** 双击 `QuantFlow-0.1.0-windows-x64.exe`。单文件版启动时会释放临时运行库，首次打开可能较慢。当前未使用商业代码签名证书。
- **Linux x64** 解压整个 `QuantFlow-0.1.0-linux-x64.tar.gz` 文件，在解压目录中双击 `QuantFlow/QuantFlow`，或在终端运行 `./QuantFlow/QuantFlow`。保留同目录的 `_internal` 文件夹。目标环境为 Ubuntu 22.04 x64 及兼容 glibc 桌面系统。
- 启动后自动打开系统默认浏览器。若未打开，复制终端显示的本机网址。只监听 `127.0.0.1`，首选 18765 端口，端口被占用时自动选择空闲端口。可用 `--port 18766` 指定首选端口，或用 `--no-browser` 仅启动本机服务。
- 保持启动窗口运行。关闭浏览器不会停止后台监控，终端内按 Ctrl+C 退出服务。机器休眠、关机、断网时无法保证盘前和盘中任务执行。应用只作研究与模拟，不向券商下单。macOS 专用的系统通知在此版本不可用，仍可查看应用内记录。

自选、研究数据、历史记录和日志独立保存到 Windows 的 `%LOCALAPPDATA%\QuantFlow` 或 Linux 的 `${XDG_DATA_HOME:-~/.local/share}/QuantFlow`。不要把个人目录打进安装包或提交到仓库。更新时退出旧程序再替换可执行文件或解压目录。

## 从源码构建

在相应系统上准备 Python 3.12、uv、Node.js 22.12+ 和 npm，Linux 还需系统的 tar 和 binutils。在仓库根目录执行以下命令。每个平台仅构建本机版本，输出目录须没有同名文件。

```sh
npm --prefix web ci
npm --prefix web run build
python packaging/desktop/build.py --output release
```

脚本使用独立临时环境、锁定的应用依赖和 PyInstaller，构建完成后在临时目录执行成品的 `--smoke`。Windows 测试独立 EXE，Linux 测试从 tar.gz 解包后的目录。通过后才复制到目标目录，并打印 SHA-256。请在项目之外或被忽略的目录保存二进制包。

## 本地自检

向启动文件追加 `--smoke`。自检使用临时空数据库和临时本机端口，关闭定时联网任务与自动浏览器，只请求自身的网页资源、市场时钟、自选和哨兵接口。删除操作仅作用于临时自选。出现 `PASS` 且退出码为 0 表示基础启动检查通过。自检不验证外部行情、完整历史回放或真实盘中运行。
