"""Collect license texts from the isolated runtime, not the user's environment."""

import sys
import sysconfig
from importlib import metadata
from pathlib import Path

target = Path(sys.argv[1])
target.mkdir(parents=True, exist_ok=True)
artifacts = []
for package in metadata.distributions():
    name = package.metadata["Name"]
    for path in package.files or ():
        if any(
            p.lower().startswith(("license", "copying", "notice")) for p in path.parts
        ):
            full = path.locate()
            if not full.is_file() or full.suffix in {".pyc", ".py"}:
                continue
            dest = target / name / Path(*path.parts[1:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(full.read_bytes())
    artifacts.append(f"{name} {package.version}")
(target / "Packages.txt").write_text(
    "\n".join(sorted(artifacts)) + "\n", encoding="utf-8"
)
license_path = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
(target / "Python.txt").write_bytes(license_path.read_bytes())
root = Path(__file__).resolve().parents[2]
for name in (
    "@fontsource-variable/inter",
    "echarts",
    "zrender",
    "tslib",
    "react",
    "react-dom",
    "scheduler",
    "lucide-react",
    "simple-icons",
):
    module = root / "web/node_modules" / name
    files = [
        p
        for p in module.iterdir()
        if p.is_file() and p.name.lower().startswith(("license", "notice", "copying"))
    ]
    for src in files:
        dest = target / "Web" / name / src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(src.read_bytes())
