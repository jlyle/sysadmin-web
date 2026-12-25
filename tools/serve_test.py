#!/usr/bin/env python3
"""Serve dist/ and answer /api with the real bridge.py, for testing the page without Pyodide.

Open http://localhost:8765/?test and the page talks to this server instead of loading Python.
"""
import http.server
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SYSADMIN_SAVE", os.path.join(tempfile.mkdtemp(), "save.json"))
sys.path[:0] = [os.path.join(ROOT, "web"), os.path.join(ROOT, "engine")]
import bridge  # noqa: E402


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=os.path.join(ROOT, "dist"), **kw)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        out = bridge.api(body["name"], json.dumps(body["args"])).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
