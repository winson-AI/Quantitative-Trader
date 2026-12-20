# QuantFlow Pocket

[Open in a browser](https://winson-ai.github.io/Quantitative-Trader/) · [中文说明](../../README.md#下载与安装) · [English](../../README.en.md#pocket-quick-start)

`index.html` is the self-contained release file. It is also the exact page inside the Android APK and HarmonyOS emulator HAP. Local CSV, simulated prices, language switching and saved settings work without a backend. A quote request uses the Android client, the HarmonyOS bridge or a normal browser fetch. Browser cross-origin policy can block external quotes. A failed request leaves the old chart labeled with its original symbol. The display uses the latest available row, which may be incomplete.

Use 30 to 5,000 ascending rows of positive daily closes. An optional header is `date,close`. Dates use `YYYY-MM-DD`. Calculations need at least five more rows than the lookback. The last two returns are shown separately. A change from long to short counts as two fills, and the final position is liquidated. Cost per fill is the sum of fee and slippage in basis points. The simple simulations differ from the full desktop strategies and cannot authorize monitoring alerts.

## Build the static web app

Install Python 3.12 and librsvg with `rsvg-convert`. From the project root run the following with a fresh output directory.

```sh
python3 packaging/mobile/site.py /tmp/quantflow-pocket
python3 -m http.server 8080 --bind 127.0.0.1 --directory /tmp/quantflow-pocket
```

Open [the local site](http://127.0.0.1:8080/). Deploy the generated files including `.nojekyll` to a static HTTPS host. The web app caches only the application files. Confirm the first online load succeeds before trying offline mode. On a browser with installation support, use the browser menu to install or add a home-screen shortcut.

Run `uv run --no-project --with playwright python tests/browser_pocket.py` with Chrome and librsvg installed. The test uses a temporary local web server and a new browser profile.
