"""Run the ASGI app and the native AppKit window in a single process."""

import ctypes
import fcntl
import logging
import os
import socket
import sys
import threading
import time
from contextlib import closing
from logging.handlers import RotatingFileHandler
from pathlib import Path

import certifi
import uvicorn


def listen(test):
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # Keeping a stable origin preserves WebKit's view preferences. If the port
    # is busy, own a new socket. Never connect to an existing service.
    try:
        server_socket.bind(("127.0.0.1", 0 if test else 18765))
    except OSError:
        server_socket.bind(("127.0.0.1", 0))
    return server_socket


def run(native, support, test):
    os.environ["QUANTFLOW_DB"] = str(support / "quantflow.sqlite3")
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    logging.basicConfig(
        level=logging.WARNING,
        handlers=[
            RotatingFileHandler(
                support / "desktop.log",
                maxBytes=1024 * 1024,
                backupCount=1,
                encoding="utf-8",
            )
        ],
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # store.DB is assigned on import. Keep this import after choosing the
    # application support directory, independent of shell environment or cwd.
    from quant.app import DIST, app

    if not (DIST / "index.html").is_file():
        raise RuntimeError("Bundled dashboard missing")
    with closing(listen(test)) as sock:
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                loop="asyncio",
                http="h11",
                ws="none",
                lifespan="on",
                access_log=False,
                log_config=None,
                proxy_headers=False,
                timeout_graceful_shutdown=4,
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            deadline = time.monotonic() + 25
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("Dashboard worker did not start")
                time.sleep(0.025)
            origin = f"http://127.0.0.1:{port}/"
            if test:
                # This file is created only under a temporary test HOME.
                (support / "verify-origin").write_text(origin, encoding="ascii")
            return native.QFRun(origin.encode("ascii"), int(test))
        finally:
            server.should_exit = True
            thread.join(timeout=8)


def main():
    test = "--verify-desktop" in sys.argv
    base = Path(sys._MEIPASS)
    native = ctypes.CDLL(str(base / "QuantFlowUI.dylib"))
    native.QFRun.argtypes = [ctypes.c_char_p, ctypes.c_int]
    native.QFRun.restype = ctypes.c_int
    native.QFError.argtypes = [ctypes.c_char_p]
    native.QFError.restype = None
    support = Path.home() / "Library/Application Support/QuantFlow"
    os.umask(0o077)
    try:
        if test and not (Path.home() / ".quantflow-test-root").is_file():
            raise RuntimeError("Desktop checks require a temporary test home")
        support.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (support / ".desktop.lock").open("a") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if not test:
                    native.QFError("QuantFlow 已在运行，请从程序坞打开窗口。".encode())
                return 2
            return run(native, support, test)
    except Exception:
        logging.getLogger("quantflow").exception("Desktop startup failed")
        if not test:
            native.QFError(
                f"启动失败，请检查存储权限及日志。\n{support / 'desktop.log'}".encode()
            )
        return 1


if __name__ == "__main__":
    status = main()
    logging.shutdown()
    # ASGI shutdown has already been requested and given time to finish.
    # Do not let an unreachable market-data feed hold the GUI open forever.
    if any(
        t.is_alive() and not t.daemon and t is not threading.main_thread()
        for t in threading.enumerate()
    ):
        os._exit(status)
    sys.exit(status)
