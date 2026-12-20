"""Build using packaging/macos/build.sh. Include only the runtime and public web UI."""

import os
import sys
from pathlib import Path

source = Path(SPECPATH)
root = source.parents[1]
stage = Path(os.environ["QF_BUILD_STAGE"])
# Only the production client may be bundled. A filled-in import template
# or an extra data file in dist must never be included in the release.
web = root / "web/dist"
for item in web.rglob("*"):
    if item.is_symlink() or (item.is_file() and item.relative_to(web).as_posix() not in {
        "index.html", "ticks.csv", "mark.svg"
    } and not (item.parent == web / "assets" and item.suffix in {".js", ".css", ".woff2"})):
        raise ValueError(f"Unexpected web artifact: {item.name}")
if (web / "ticks.csv").read_text().strip() != "timestamp,price,volume,symbol":
    raise ValueError("The Tick template must contain only the header")

analysis = Analysis(
    [str(source / "launcher.py")],
    pathex=[str(root)],
    binaries=[(str(stage / "QuantFlowUI.dylib"), ".")],
    datas=[(str(root / "web/dist"), "web/dist"), (str(stage / "Licenses"), "Licenses")],
    hiddenimports=[
        "anyio._backends._asyncio",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.lifespan.on",
        "websockets.sync.client",
    ],
    excludes=["tkinter", "pytest", "IPython", "tests"],
)
# Relocatable CPython from uv can embed the builder's full home path in
# sysconfig. Recompile a temporary sanitized copy without touching Python.
modules = []
for name, filename, kind in analysis.pure:
    if name.startswith("_sysconfigdata_"):
        text = Path(filename).read_text(encoding="utf-8")
        for prefix in (str(Path(sys.base_prefix).resolve()), sys.base_prefix, str(Path.home())):
            text = text.replace(prefix, "/opt/quantflow-runtime")
        cleaned = stage / (name + ".py")
        cleaned.write_text(text, encoding="utf-8")
        filename = str(cleaned)
    modules.append((name, filename, kind))
archive = PYZ(modules)
exe = EXE(
    archive, analysis.scripts, [],
    name="QuantFlow", exclude_binaries=True, console=False, target_arch="arm64",
    argv_emulation=False, debug=False, upx=False, strip=False,
)
files = COLLECT(exe, analysis.binaries, analysis.datas, name="QuantFlow", upx=False, strip=False)
bundle = BUNDLE(
    files, name="QuantFlow.app", icon=str(stage / "QuantFlow.icns"),
    bundle_identifier="io.github.winson-ai.QuantFlow",
    version="0.1.0",
    info_plist={
        "CFBundleDisplayName": "QuantFlow",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "1",
        "CFBundleDevelopmentRegion": "zh_CN",
        "CFBundleLocalizations": ["zh_CN", "en"],
        "LSApplicationCategoryType": "public.app-category.finance",
        "LSMinimumSystemVersion": "14.0",
        "LSMultipleInstancesProhibited": True,
        "NSHighResolutionCapable": True,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "NSSupportsAutomaticGraphicsSwitching": True,
    },
)
