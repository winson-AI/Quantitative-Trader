# QuantFlow · Multi-market quantitative research

[中文](README.md) · **[Download v0.1.0](https://github.com/winson-AI/Quantitative-Trader/releases/tag/v0.1.0)** · [Installation](#download-and-install) · [Open Pocket](https://winson-ai.github.io/Quantitative-Trader/)

Research mainland Chinese and US stocks, ETFs, Chinese mutual funds and equity index futures. Explore an idea, account for trading costs, compare it with a baseline and revisit it on new data. The IH0 overnight study is one worked example. QuantFlow runs locally and has no broker connection or order execution.

https://github.com/user-attachments/assets/39e7f040-cef7-4684-b1ee-2312d35ae3d1

[1080p film](https://github.com/winson-AI/Quantitative-Trader/raw/refs/heads/main/video/QuantFlow.mp4) · [English subtitles](video/QuantFlow.en.srt) · [Chinese subtitles](video/QuantFlow.zh-CN.srt) · [Chapters](video/README.md). The film has Mandarin narration. Load the English SRT alongside the downloaded MP4 in a compatible player.

## Download and install

Choose **Desktop** for the full research engine, scheduled market briefs, local AI and futures monitoring. The desktop dashboard is in Chinese. **Pocket** runs on its own, with English and Chinese controls for daily analysis.

| Platform | Download | Installation |
| --- | --- | --- |
| macOS 14+ on Apple Silicon | [Disk image](https://github.com/winson-AI/Quantitative-Trader/releases/download/v0.1.0/QuantFlow-0.1.0-macOS-arm64.dmg) | Open the DMG, drag QuantFlow into Applications, eject the image and launch. Press ⌘B to open in a browser or ⌘Q to quit. |
| Windows x64 | [Standalone EXE](https://github.com/winson-AI/Quantitative-Trader/releases/download/v0.1.0/QuantFlow-0.1.0-windows-x64.exe) | Run the EXE. Keep the console open while using the dashboard. Ctrl+C stops the server. |
| Linux x64, Ubuntu 22.04 or compatible | [Compressed folder](https://github.com/winson-AI/Quantitative-Trader/releases/download/v0.1.0/QuantFlow-0.1.0-linux-x64.tar.gz) | Extract the entire archive, keep the `_internal` directory and run `./QuantFlow/QuantFlow`. Press Ctrl+C to stop. |
| Android 8.0+ with System WebView | [Signed universal APK](https://github.com/winson-AI/Quantitative-Trader/releases/download/v0.1.0/QuantFlow-0.1.0-android.apk) | Open the APK on your device, confirm the installation and launch QuantFlow. The bundled page needs no server. |
| HarmonyOS NEXT phones and other browsers | [Web app](https://winson-ai.github.io/Quantitative-Trader/) · [Offline HTML](https://github.com/winson-AI/Quantitative-Trader/releases/download/v0.1.0/QuantFlow-0.1.0-portable.html) | Open Pocket in the browser. Add it to your home screen where supported. The downloadable file runs offline in a modern browser. |
| HarmonyOS NEXT emulator, API 12+ | [Unsigned debug HAP](https://github.com/winson-AI/Quantitative-Trader/releases/download/v0.1.0/QuantFlow-0.1.0-harmony-emulator.hap) | Start one DevEco emulator and run `hdc install QuantFlow-0.1.0-harmony-emulator.hap`. The HAP is for emulators only. Physical devices require appropriate signing and provisioning. |

Check the downloaded package against [SHA256SUMS.txt](https://github.com/winson-AI/Quantitative-Trader/releases/download/v0.1.0/SHA256SUMS.txt). Use `shasum -a 256 FILE` on macOS, `sha256sum FILE` on Linux or `Get-FileHash FILE -Algorithm SHA256` in Windows PowerShell. The macOS build is ad-hoc signed and lacks Apple notarization. The Windows build has no publisher signature. Your system may warn or block launch. Verify the source before proceeding. The [source installation](#run-from-source) is also available.

Desktop bundles include the backend and UI. They listen on loopback only, preferring port 18765. If busy, a free port is chosen. Use the window that opens or copy the URL printed by the launcher. Closing the browser or Mac window leaves the process running. Keep the process awake and online for scheduled tasks. System notifications are macOS only.

## First session on desktop

1. In **行情看板** (Watchlist), click **＋**, pick an asset class and add a symbol. Try `600519`, `000001.SZ`, `MSFT`, `BRK-B`, `QQQ`, `110022` or `IF0`. Six digits can identify a stock or a fund. Select the type first. The initial nine assets are examples. You can follow up to 60.
2. Select an instrument and open **数据已校验** (Data checks). Inspect source, session date and cross-check status. Quotes can be delayed. The dashboard can retain an old chart while withholding a signal.
3. In **策略回测** (Backtest), select the date range and cost. Compare trend following, a channel breakout and Bollinger-band mean reversion. These desktop daily rules use long or flat exposure. A weak score does not open a short position. Signals use the close and simulate execution at the next open, or the next published NAV for funds. The default cost is 10 basis points per side.
4. **AI 分析** (AI analysis) explains a local logistic regression using returns, momentum, volatility and moving-average distance. It requires 181 daily bars and holds out the latest 60 labeled examples for evaluation. The score is uncalibrated. Compare it with the baseline before interpreting it. **研究动态** fetches recent quantitative trading preprints for reading. Papers never change a rule automatically.
5. **盘前简报** (Briefings) starts five minutes before each market's regular open, at 09:25 in Shanghai or New York local time. Inspect the date, missing data and catch-up labels. Holidays and shortened sessions use the bundled calendar. Beyond coverage, scheduled analysis for that market stops.

## Test and revise a personal rule

Under **策略微调** (Tuning), select a symbol and strategy. Enter parameters directly, describe a numeric rule in supported Chinese phrases, or import chronological UTF-8 ticks using the [CSV template](web/public/ticks.csv). Use exchange-local times or ISO timestamps with explicit offsets. The limit is 100,000 trades and 5 MiB. Mutual funds use manual rules because they publish NAVs.

Click **提交并联网回归** to retrieve recent closed sessions. The baseline and candidate use identical observations and fees. Review net return, drawdown, Sharpe ratio, trades and stop triggers. Stale, conflicting or insufficient data blocks the check. Calibration samples can overlap the full history. Repeated tuning on a holdout weakens its value.

**应用此版本** applies a validated version to future research for that symbol. **经验库** stores parameters, fees and revisions. Raw tick files and the original prose are not archived. Every two completed sessions, the local service rechecks eligible strategies. Failed checks retain earlier reports and wait for valid data. See the [two-session audit](validation/two-day-2026-12-20.md).

## Futures monitoring and evidence

**期货哨兵** (Sentinel) follows IF0, IH0, IC0 and IM0 during the Chinese index futures day session. Continuous symbols can roll between contract months and cannot be traded directly. Check the resolved month before interpreting a move. A backup feed must agree with the contract and timing checks. Unresolved discrepancies suspend new directional alerts. A full two-day replay requires 240 ordered one-minute bars per session.

The system evaluates long and short rules separately and records missed checks. Historical simulations, online paper samples and price alerts are distinct. The [five-year IH0 study](validation/ih-night-2026-12-20.md) examines entry and exit timing, overnight gaps, fixed and dynamic sizing, fees and slippage. It holds out 240 sessions and evaluates the last two separately. Removing the three strongest exit dates is part of the stress test. Neither direction qualified in the included report. Other index futures use a [separate swing study](validation/swing-2026-12-20.md). All figures are simulations. Feed gaps, liquidity and execution can materially change outcomes.

## Pocket quick start

Choose an example or enter `sh600519`, `usAAPL.OQ`, `sh510300`, `110022` or `IH0` and tap **Get data**. DEMO is synthetic. Adjust lookback, exposure, fees and slippage. **Save preset** keeps those settings and the selected language on this device. Paste 30–5,000 ascending `date,close` rows under **Import daily closes** to work offline.

Pocket uses simplified long, short or two-way simulations. Signals execute at the next close. The final two rows carry the previous position and include liquidation costs at the end. A single provider supplies each series, the last bar may be incomplete and fund NAV excludes distributions. The calculation excludes leverage, rolls, borrow constraints and redemption rules. Browsers may block cross-origin quotes. The native clients use restricted HTTPS adapters. Pocket does not run the desktop AI, background monitoring or multi-source regression jobs.

## Data and privacy

Queries send symbols to public providers. Local databases, logs, personal ticks and signing keys are excluded from the source distribution. The repository includes historical simulation reports and selected trade ledgers. Rebuilding the studies requires corresponding market data. There is no bundled personal database or automatic sync between editions.

| Edition | Local data directory |
| --- | --- |
| macOS | `~/Library/Application Support/QuantFlow` |
| Windows | `%LOCALAPPDATA%\QuantFlow` |
| Linux | `$XDG_DATA_HOME/QuantFlow` or `~/.local/share/QuantFlow` |
| Source | `.data/` in the project directory |

## Run from source

Install Python 3.12, uv, Node.js 22.12+ and npm. From the repository root, run the following commands in order.

```sh
uv sync --locked --python 3.12
npm --prefix web ci
npm --prefix web run build
uv run --no-sync python -m uvicorn quant.app:app --host 127.0.0.1 --port 8765
```

Open [the local dashboard](http://127.0.0.1:8765/). Run only one server per database. Use Ctrl+C to stop. Run `uv run --no-sync pytest -q` for isolated tests and `uv run --no-sync ruff check quant tests` for static checks.

Build references are available for [macOS](packaging/macos/README.md), [Windows and Linux](packaging/desktop/README.md), [Android](packaging/android/README.md), [HarmonyOS](packaging/harmony/README.md) and [Pocket](packaging/mobile/README.md). Research results do not predict future returns.
