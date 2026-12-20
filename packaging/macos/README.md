# QuantFlow for macOS

支持 Apple Silicon 和 macOS 14 及以上版本。将磁盘映像内的 QuantFlow 拖到「应用程序」，推出映像后启动。已内置 Python 后端和打包网页，使用系统 WebKit。同步行情和论文需要网络。

- 首次启动时，桌面版在 `~/Library/Application Support/QuantFlow` 创建独立数据库和滚动日志。不会导入源码版数据库。升级应用不需要删除此目录。
- 仅监听 `127.0.0.1`，默认端口 18765。端口忙时由系统选择空闲端口，不会接入已有服务。⌘B 用浏览器打开，⌘1 恢复窗口，⌘Q 退出应用和服务。关闭窗口后会继续运行，休眠和断网会影响监控。
- 本构建使用 ad-hoc 签名验证内容完整性。没有 Developer ID 或 Apple 公证，下载后系统可能阻止启动。请核对可信发布页和 SHA-256，不需要关闭 Gatekeeper。

## 构建与核验

构建机需要 Apple Silicon、Xcode 命令行工具、uv、Python 3.12、Node.js 22.12+ 和 npm。在仓库根目录执行下列命令，使用新的输出目录。

```sh
(cd web && npm ci && npm run build)
packaging/macos/build.sh /tmp/quantflow-out
python3 -B packaging/macos/verify.py /tmp/quantflow-out/QuantFlow-0.1.0-macOS-arm64.dmg
```

验收脚本仅使用 Python 标准库。构建脚本使用隔离环境和锁定的应用依赖，生成图标和原生窗口桥接库，检查网页资源、Tick 模板及嵌入路径，核验应用和 DMG 的临时签名，并打印 SHA-256。所有构建阶段均不读取个人数据库。

验收需要可用的 macOS 图形会话。脚本将镜像只读挂载，在临时目录中复制应用、卸载镜像、检查签名和架构，以临时 HOME 连续启动应用两次。真实服务会请求公开行情，WebKit 在屏幕外渲染正式界面。验收仅删除临时自选中的 AAPL，并在第二次启动检查持久化。临时目录随后清理。
