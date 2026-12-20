"""Start QuantFlow locally on Windows or Linux. No external runtime is needed."""

import argparse
import json
import logging
import multiprocessing
import os
import socket
import sys
import threading
import time
import webbrowser
from contextlib import asynccontextmanager, closing, contextmanager
from http.client import HTTPConnection
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import TemporaryDirectory

import certifi
import uvicorn


def data_dir():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        if not base.is_absolute():
            base = Path.home() / ".local/share"
    return base / "QuantFlow"


@contextmanager
def single_instance(directory):
    with (directory / ".desktop.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                if handle.tell() == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(
                "QuantFlow is already running or the data directory is locked."
            ) from exc
        yield


def bind_socket(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        sock.bind(("127.0.0.1", 0))
    return sock


def offline_guard(event, args):
    """A smoke check must fail on any DNS lookup or request outside loopback."""
    if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
        raise RuntimeError("Unexpected DNS request during smoke check")
    if event in {"socket.connect", "socket.sendto"}:
        address = args[1]
        if not isinstance(address, tuple) or address[0] != "127.0.0.1":
            raise RuntimeError("Unexpected remote call during smoke check")


def request(port, route, method="GET"):
    with closing(HTTPConnection("127.0.0.1", port, timeout=8)) as http:
        http.request(method, route)
        response = http.getresponse()
        body = response.read()
        if response.status != 200:
            raise RuntimeError(f"{route}: HTTP {response.status}")
        return body


def verify(port):
    import re

    index = request(port, "/").decode()
    if "QuantFlow" not in index or 'id="root"' not in index:
        raise RuntimeError("Missing dashboard")
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', index)
    if not assets or not all(request(port, file) for file in assets):
        raise RuntimeError("Missing dashboard assets")
    if request(port, "/ticks.csv").strip() != b"timestamp,price,volume,symbol":
        raise RuntimeError("Tick template is not empty")
    before = json.loads(request(port, "/api/dashboard"))
    if set(before["clocks"]) != {"CN", "US", "CFFEX"} or not before["watch"]:
        raise RuntimeError("No market clocks or starter list")
    symbol = before["watch"][0]["symbol"]
    request(port, "/api/watch/" + symbol, "DELETE")
    after = json.loads(request(port, "/api/dashboard"))
    if len(before["watch"]) != len(after["watch"]) + 1:
        raise RuntimeError("Temporary watchlist write failed")
    status = json.loads(request(port, "/api/sentinel"))
    if not status:
        raise RuntimeError("Sentinel response is empty")
    print(
        "PASS: bundled UI, clock zones, local API, isolated SQLite and sentinel",
        flush=True,
    )


def run(directory, *, smoke, no_browser, port):
    # Set DB before the first quant import. Never open a source installation's DB.
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ["QUANTFLOW_DB"] = str(directory / "quantflow.sqlite3")
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    logging.basicConfig(
        level=logging.WARNING,
        handlers=[
            RotatingFileHandler(
                directory / "desktop.log",
                maxBytes=1024 * 1024,
                backupCount=1,
                encoding="utf-8",
            )
        ],
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    from quant import store
    from quant.app import DIST, app

    if (
        not (DIST / "index.html").is_file()
        or store.DB != directory / "quantflow.sqlite3"
    ):
        raise RuntimeError("Invalid bundle or data directory")
    if smoke:
        # Real API and web assets, but no quote, research or scheduling workers.
        @asynccontextmanager
        async def isolated(_app):
            store.init()
            yield

        app.router.lifespan_context = isolated
    with single_instance(directory), closing(bind_socket(0 if smoke else port)) as sock:
        actual = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=actual,
                loop="asyncio",
                http="h11",
                ws="none",
                lifespan="on",
                proxy_headers=False,
                log_config=None,
                access_log=False,
                timeout_graceful_shutdown=5,
            )
        )
        worker = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        worker.start()
        try:
            deadline = time.monotonic() + 35
            while not server.started:
                if not worker.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Service did not start, see desktop.log")
                time.sleep(0.05)
            if smoke:
                verify(actual)
                return
            address = f"http://127.0.0.1:{actual}/"
            print(
                f"QuantFlow 0.1.0   {address}\nKeep this window open. Press Ctrl+C to stop.",
                flush=True,
            )
            if not no_browser:
                try:
                    webbrowser.open(address, new=2)
                except (OSError, webbrowser.Error):
                    print("Open the address above in your browser.")
            while worker.is_alive():
                worker.join(0.5)
        except KeyboardInterrupt:
            print("Stopping QuantFlow...", flush=True)
        finally:
            server.should_exit = True
            worker.join(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Test a temporary installation without external requests",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the URL without opening a browser",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=18765,
        help="Preferred loopback port, zero asks the OS",
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be 0 to 65535")
    if os.name != "nt":
        os.umask(0o077)
        # Linux child processes such as xdg-open must use their system libraries.
        if getattr(sys, "frozen", False):
            old = os.environ.get("LD_LIBRARY_PATH_ORIG")
            if old:
                os.environ["LD_LIBRARY_PATH"] = old
            else:
                os.environ.pop("LD_LIBRARY_PATH", None)
    if args.smoke:
        sys.addaudithook(offline_guard)
        with TemporaryDirectory(prefix="quantflow-check-") as temp:
            try:
                run(Path(temp), smoke=True, no_browser=True, port=0)
            finally:
                logging.shutdown()
    else:
        run(data_dir(), smoke=False, no_browser=args.no_browser, port=args.port)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    main()
