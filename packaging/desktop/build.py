"""Build and smoke-test the native Windows x64 or Linux x64 package."""

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[1]
WEB = ROOT / "web/dist"
VERSION = "0.1.0"


def execute(*args, cwd=ROOT):
    subprocess.run(
        args, check=True, cwd=cwd, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    )


def check_assets():
    if not (WEB / "index.html").is_file() or not any((WEB / "assets").glob("*.js")):
        raise ValueError("Build web/dist with npm ci and npm run build in web/ first")
    if (WEB / "ticks.csv").read_text(
        encoding="utf-8"
    ).strip() != "timestamp,price,volume,symbol":
        raise ValueError("Only an empty Tick import template may be shipped")
    for f in WEB.rglob("*"):
        if f.is_symlink() or (
            f.is_file()
            and f.relative_to(WEB).as_posix()
            not in {"index.html", "mark.svg", "ticks.csv"}
            and not (
                f.parent == WEB / "assets" and f.suffix in {".js", ".css", ".woff2"}
            )
        ):
            raise ValueError(f"Unexpected file in web/dist: {f.name}")


def build(work, windows):
    deps = work / "requirements.txt"
    env = work / "env"
    execute(
        "uv",
        "export",
        "--frozen",
        "--no-dev",
        "--no-emit-project",
        "--no-hashes",
        "--no-header",
        "--output-file",
        deps,
    )
    execute("uv", "venv", "--python", "3.12", env)
    python = env / ("Scripts/python.exe" if windows else "bin/python")
    execute(
        "uv",
        "pip",
        "install",
        "--python",
        python,
        "-r",
        deps,
        "pyinstaller==6.22.3",
        "pyinstaller-hooks-contrib==2026.11",
        "tzdata>=2025.2",
    )
    execute(python, SOURCE / "licenses.py", work / "Licenses")
    name = f"QuantFlow-{VERSION}-windows-x64" if windows else "QuantFlow"
    opts = ["--onefile"] if windows else ["--onedir"]
    if windows:
        execute(python, SOURCE / "icon.py", work / "QuantFlow.ico")
        opts += ["--icon", work / "QuantFlow.ico"]
    execute(
        python,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--log-level",
        "WARN",
        "--noupx",
        "--console",
        "--name",
        name,
        *opts,
        "--distpath",
        work / "dist",
        "--workpath",
        work / "build",
        "--specpath",
        work,
        "--paths",
        ROOT,
        "--add-data",
        f"{WEB}{os.pathsep}web/dist",
        "--add-data",
        f"{work / 'Licenses'}{os.pathsep}Licenses",
        "--hidden-import",
        "anyio._backends._asyncio",
        "--hidden-import",
        "uvicorn.loops.asyncio",
        "--hidden-import",
        "uvicorn.protocols.http.h11_impl",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "websockets.sync.client",
        "--collect-all",
        "tzdata",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "tests",
        SOURCE / "launcher.py",
    )
    if windows:
        binary = work / "dist" / (name + ".exe")
        execute(binary, "--smoke", cwd=work)
        return binary
    folder = work / "dist" / name
    shutil.copyfile(SOURCE / "README.md", folder / "README.md")
    archive = work / f"QuantFlow-{VERSION}-linux-x64.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(folder, arcname=name)
    install = work / "installed"
    # Inspect and exercise the extracted archive, not the build tree.
    execute("mkdir", "-p", install)
    execute("tar", "-xzf", archive, "-C", install)
    execute(install / name / name, "--smoke", cwd=install)
    return archive


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True, help="Release output folder")
    args = cli.parse_args()
    if sys.platform not in ("win32", "linux") or platform.machine().lower() not in (
        "x86_64",
        "amd64",
    ):
        cli.error(
            "Cross-compilation is unsupported. Build on Windows x64 or Linux x64."
        )
    check_assets()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="qf-build-") as temp:
        artifact = build(Path(temp), sys.platform == "win32")
        dest = output / artifact.name
        if dest.exists():
            raise FileExistsError(f"Choose a fresh destination: {dest}")
        shutil.copy2(artifact, dest)
        with dest.open("rb") as f:
            print(hashlib.file_digest(f, "sha256").hexdigest(), dest.name)


if __name__ == "__main__":
    main()
