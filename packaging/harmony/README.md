# QuantFlow · HarmonyOS NEXT 模拟器版

v0.1.0 的 `QuantFlow-0.1.0-harmony-emulator.hap` 是未签名的调试包，供 DevEco 模拟器使用。应用内置[移动端页面](../mobile/index.html)，可直接运行演示、导入 CSV 文本、回测和保存参数，无需启动桌面服务。行情查询需要网络，结果仅供研究。

## 安装和验证

先在 DevEco Studio 中启动 HarmonyOS 模拟器。使用 SDK 附带的 [hdc](https://developer.huawei.com/consumer/en/doc/doccenter-capabilities/hdc) 列出设备，把模拟器的连接标识填入下方变量。在 HAP 所在目录运行以下命令。

```sh
hdc list targets
EMU='替换为模拟器连接标识'
hdc -t "$EMU" install QuantFlow-0.1.0-harmony-emulator.hap
hdc -t "$EMU" shell aa start -a EntryAbility -b io.github.quantflow.mobile
```

项目允许手机、平板和二合一设备，最低 API 12，目标 API 21。本次在 API 21 二合一模拟器安装并启动，点按验证 A 股、美股、ETF、基金、IH0、语言切换及回测展示。未进行真机测试。

## 从源码构建

本次使用 macOS 和 DevEco Studio 6.0.1 自带工具。安装在其他位置时，先将 `DEVECO_HOME` 指向含 `tools`、`sdk` 和 `jbr` 的目录。从仓库根目录运行以下命令。

```sh
./packaging/harmony/build.sh
```

脚本将同仓库的 HTML 复制为本地资源，调用 ohpm 和 Hvigor 后核对包内 HTML。输出文件为 `packaging/harmony/entry/build/default/outputs/default/entry-default-unsigned.hap`。工程未配置签名，构建工具对此会显示提示。

## 权限和签名

应用只声明网络权限。ArkWeb 加载内置 HTML，阻止外部页面导航和浏览器直接联网。只读接口 `window.QuantFlowQuotes.get(url)` 返回文本，原生层仅请求限定的腾讯日线、新浪股指期货日线和天天基金净值地址，不跟随 HTTP 重定向。基金脚本按文本解析。预设由页面的本地存储保存。

[华为调试说明](https://developer.huawei.com/consumer/cn/doc/app/agc-help-debug-overview-0000001955332054/)规定，真机调试需要签名。开发者可以为本项目使用 DevEco 自动签名，或注册调试设备并配置对应的调试证书、Profile 和密钥。应用市场分发需要[发布证书和匹配的发布 Profile](https://developer.huawei.com/consumer/cn/doc/app/agc-help-release-profile-0000002248341090/)，按[官方说明](https://developer.huawei.com/consumer/cn/doc/atomic-faqs/faqs-technology-51/)构建发布 APP。本仓库不含签名材料，请勿提交私钥或带有密码的本地签名配置。
