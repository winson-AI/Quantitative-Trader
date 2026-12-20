"""Reject private build paths and data archives before creating a disk image."""

import marshal
import sys
from pathlib import Path
from zipfile import ZipFile

from PyInstaller.archive.readers import CArchiveReader

app = Path(sys.argv[1]).resolve()
home = (str(Path.home()) + "/").encode()
for path in app.rglob("*"):
    if path.is_symlink() and not path.resolve().is_relative_to(app):
        raise ValueError(f"External symlink in app: {path.name}")
    if not path.is_file():
        continue
    if (
        path.suffix in {".db", ".sqlite", ".sqlite3", ".log", ".env"}
        or ".data" in path.parts
    ):
        raise ValueError(f"Unexpected data in app: {path.name}")
    if home in path.read_bytes():
        raise ValueError(f"Personal path detected in {path.name}")
    if path.suffix == ".zip":
        with ZipFile(path) as zf:
            if any(home in zf.read(name) for name in zf.namelist()):
                raise ValueError(f"Personal path in {path.name}")
exe = CArchiveReader(str(app / "Contents/MacOS/QuantFlow"))
for name in exe.toc:
    if name.endswith(".pyz"):
        archive = exe.open_embedded_archive(name)
        for module in archive.toc:
            if home in marshal.dumps(archive.extract(module)):
                raise ValueError(f"Personal path in {module}")
    elif home in exe.extract(name):
        raise ValueError(f"Personal path in launcher {name}")
print("No packaged databases, logs, external symlinks or build home path.")
