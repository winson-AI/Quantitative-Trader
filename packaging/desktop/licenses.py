"""Bundle runtime notices directly from the build environment."""

import sys
import sysconfig
from importlib import metadata
from pathlib import Path

output = Path(sys.argv[1])
root = Path(__file__).resolve().parents[2]
output.mkdir(parents=True, exist_ok=True)
stdlib = Path(sysconfig.get_path("stdlib"))
for path in (
    stdlib / "LICENSE.txt",
    Path(sys.base_prefix) / "LICENSE.txt",
    Path("/usr/share/doc/python3.12/copyright"),
):
    if path.is_file():
        (output / "Python.txt").write_bytes(path.read_bytes())
        break
else:
    raise FileNotFoundError("Missing CPython license")
for pkg in metadata.distributions():
    for path in pkg.files or ():
        if ".." in path.parts or path.is_absolute():
            continue
        if any(
            p.lower().startswith(("license", "notice", "copying")) for p in path.parts
        ):
            src = path.locate()
            if src.is_file() and src.suffix not in {".py", ".pyc"}:
                dest = output / pkg.metadata["Name"] / Path(*path.parts[1:])
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())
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
    folder = root / "web/node_modules" / name
    for file in folder.iterdir():
        if file.is_file() and file.name.lower().startswith(
            ("license", "notice", "copying", "copyright")
        ):
            dest = output / "Web" / name / file.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(file.read_bytes())
