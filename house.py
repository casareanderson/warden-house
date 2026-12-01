"""Run the Warden House collector and local game."""
import argparse
import ipaddress
import json
import os
import pkgutil
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from agent_bridge import serve_stdio
from discovery import collect, init_db

ASSETS = {"index.html": "text/html; charset=utf-8", "house.css": "text/css",
          "phaser.min.js": "text/javascript", "game.js": "text/javascript",
          "console.js": "text/javascript", "house-data.js": "text/javascript", "warden.svg": "image/svg+xml"}


def response(path, snapshot):
    if path == "/api/inventory":
        return 200, "application/json", snapshot
    name = "index.html" if path == "/" else path.removeprefix("/")
    if name not in ASSETS:
        return 404, "text/plain", b"Unknown resource"
    data = pkgutil.get_data("house", name)
    if name == "index.html":
        data = data.replace(b'data-source="example"', b'data-source="collector"')
    return 200, ASSETS[name], data


def serve(db, options):
    def refresh():
        return json.dumps(collect(db, options.leases, options.router, options.hermes_state)).encode()

    current = refresh()
    changed = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            allowed = {f"{name}:{self.server.server_port}" for name in ("localhost", "127.0.0.1")}
            if self.server.server_port == 80:
                allowed.update(("localhost", "127.0.0.1"))
            if self.headers.get("Host") not in allowed:
                self.send_error(403)
                return
            code, kind, data = response(urlsplit(self.path).path, current)
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    def watch():
        nonlocal current
        while not changed.wait(30):
            try:
                current = refresh()
            except (OSError, sqlite3.Error) as error:
                print(f"Inventory refresh failed: {error}", file=sys.stderr, flush=True)

    with ThreadingHTTPServer(("127.0.0.1", options.port), Handler) as server:
        worker = threading.Thread(target=watch)
        worker.start()
        print(f"Warden House running at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            changed.set()
            worker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leases", type=Path, help="dnsmasq lease file or refreshed export")
    parser.add_argument("--router", type=ipaddress.IPv4Address, help="router that issued the supplied leases")
    parser.add_argument("--hermes-state", type=Path, default=Path(os.environ.get("HERMES_HOME", Path.home()/".hermes"))/"gateway_state.json")
    parser.add_argument("--state-dir", type=Path, default=Path(os.environ.get("XDG_STATE_HOME", Path.home()/".local/state"))/"warden-house")
    parser.add_argument("--port", type=int, default=8080)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mcp", action="store_true", help="serve read-only inventory tools over stdio")
    mode.add_argument("--once", action="store_true", help="collect, update history and print JSON")
    options = parser.parse_args()
    if options.router:
        options.router = str(options.router)
    if not 0 <= options.port <= 65535:
        parser.error("port must be between 0 and 65535")
    if options.mcp:
        serve_stdio(options.state_dir)
        return
    os.umask(0o077)
    options.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(options.state_dir / "history.sqlite3", check_same_thread=False)
    try:
        init_db(db)
        if options.once:
            print(json.dumps(collect(db, options.leases, options.router, options.hermes_state), indent=2))
        else:
            serve(db, options)
    finally:
        db.close()


if __name__ == "__main__":
    main()
