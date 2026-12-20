"""Build an offline-capable static copy of Pocket, without any local user data."""

import subprocess
import sys
from hashlib import sha256
from pathlib import Path

here = Path(__file__).resolve().parent


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    page = (here / "index.html").read_text(encoding="utf-8")
    page = page.replace(
        "</head>",
        '<link rel="manifest" href="./app.webmanifest">\n'
        '<link rel="apple-touch-icon" href="./mark-192.png">\n'
        '<meta name="theme-color" content="#09121b">\n</head>',
    ).replace(
        "</body>",
        "<script>if ('serviceWorker' in navigator) navigator.serviceWorker"
        ".register('./worker.js').catch(()=>{});</script>\n</body>",
    )
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / ".nojekyll").touch()
    mark = here.parents[1] / "web/public/mark.svg"
    for size in [192, 512]:
        subprocess.run(
            [
                "rsvg-convert",
                "-w",
                str(size),
                "-h",
                str(size),
                "-b",
                "#09121b",
                "-o",
                str(out / f"mark-{size}.png"),
                str(mark),
            ],
            check=True,
        )
    manifest = (here / "app.webmanifest").read_bytes()
    (out / "app.webmanifest").write_bytes(manifest)
    worker = (here / "worker.js").read_text(encoding="utf-8")
    fingerprint = sha256(page.encode() + manifest + mark.read_bytes() + worker.encode())
    (out / "worker.js").write_text(
        worker.replace("__BUILD__", fingerprint.hexdigest()[:16]), encoding="utf-8"
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]))
