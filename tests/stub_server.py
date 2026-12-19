"""A tiny local HTTP server so checker tests never touch the real network."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass

    def _reply(self, code, body=b"ok", location=None):
        self.send_response(code)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Length", str(len(body)) if self.command == "GET" else "0")
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)

    def _route(self):
        path = self.path
        if path == "/ok":
            self._reply(200)
        elif path == "/missing":
            self._reply(404, b"nope")
        elif path == "/redir1":
            self._reply(301, location="/redir2")
        elif path == "/redir2":
            self._reply(302, location="/ok")
        elif path == "/loop":
            self._reply(302, location="/loop")
        elif path == "/head-refused":
            self._reply(405 if self.command == "HEAD" else 200)
        elif path == "/slow":
            time.sleep(0.4)
            self._reply(200)
        elif path == "/flaky":
            self.server.flaky_hits += 1
            self._reply(503 if self.server.flaky_hits == 1 else 200)
        elif path == "/sitemap.xml":
            base = f"http://127.0.0.1:{self.server.server_port}"
            body = (f"<urlset><url><loc>{base}/ok</loc></url>"
                    f"<url><loc>{base}/missing</loc></url></urlset>").encode()
            self._reply(200, body)
        else:
            self._reply(404, b"unknown")

    do_GET = _route
    do_HEAD = _route


def start_stub() -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.flaky_hits = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"
