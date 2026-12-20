# QuantFlow Android

## 安装与使用

1. 从项目 Release 下载 `QuantFlow-0.1.0-android.apk`，核对发布页的 SHA-256。手机或模拟器需要 Android 8.0（API 26）及以上版本，并启用新版 Android System WebView。单个 APK 无原生库依赖，适用于 ARM 和 x86 系列。
2. 在设备上点开 APK 安装。如系统提示，可仅为本次使用的下载或文件管理应用允许安装，安装后可关闭该权限。使用 Android SDK 的开发者也可在目标模拟器上执行 `adb -s <模拟器序列号> install -r QuantFlow-0.1.0-android.apk`。
3. 打开 QuantFlow 即可离线操作。首次图表明确标记为模拟数据。切换策略、方向和成本可重新计算，点「保存参数」保留本机设置。展开「导入个人日线 CSV」可粘贴 30 至 5,000 条按日期升序的 `date,close` 记录。导入内容只在当前页面处理，切换服务或重开页面前请自行保留原始文件。
4. 点标的快捷键或「联网查询」获取公开日线。查询会把代码发送至对应行情源。图表使用单一来源，末条数据可能延迟或尚未收盘。查询失败时原图保持不变。内置版用于模拟研究，无下单、后台哨兵或定时推送。

如已有自建服务，点屏幕上方「切换服务」或 **Switch service**，输入可信的 HTTPS 根地址，可带端口，然后点「连接服务」。站点应使用设备认可的证书，页面和 API 放在同一来源。不能直接填电脑的 HTTP 地址。自建服务有独立的页面、数据与访问控制，内置版数据不会自动同步。使用系统返回键逐页后退，在服务首页返回内置版，也可随时选择「使用内置」。

## 构建

在 macOS 或 Linux 安装 JDK 17、Python 3、Android SDK Platform 36 和 Build Tools 36.0.0。设置 `ANDROID_HOME`，确保 `javac`、`java`、`keytool` 在 PATH 中。在仓库根目录运行以下命令即可打包 [移动端页面](../mobile/index.html)。

```sh
# 仅在为独立发行版首次创建新签名时使用
python3 packaging/android/build.py --init-key

# 后续构建复用原签名
python3 packaging/android/build.py
```

默认产物位于 `/tmp/qf-release/QuantFlow-0.1.0-android.apk`。可用 `--output` 指定其他 APK 路径。脚本只将指定 HTML 内置为 `assets/index.html`，编译 Java 后使用 zipalign 和 apksigner 签名、验签。应用仅声明 `INTERNET` 权限，包名为 `io.github.winsonai.quantflow`。

签名文件留在仓库外的用户私有目录 `~/.local/share/quantflow-android-signing/`。发行方应安全备份整个目录并限制访问，禁止提交到仓库或作为附件上传。升级同一应用须沿用原签名并递增 AndroidManifest.xml 的 versionCode。自行新建身份编译的包不能直接覆盖其他签名的安装。

## 验证

离线检查 HTTPS 来源、允许的行情路径和代码格式。

```sh
cd packaging/android
classes=$(mktemp -d)
javac -d "$classes" src/Policy.java tests/PolicyTest.java
java -cp "$classes" io.github.winsonai.quantflow.PolicyTest
```

在隔离的测试模拟器上，可将 `tests/smoke.html` 作为 `build.py` 的位置参数并指定独立的测试文件名。测试页会请求四类公开数据，显示状态码、长度和 MIME 类型。越界域名及附加参数应显示 403。每次重开页面，本地存储计数递增。请勿将此测试包用于发布。
