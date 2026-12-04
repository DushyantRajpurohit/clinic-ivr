"""Tiny HTTP server for run-e2e.sh: records each webhook POST and checks its HMAC signature."""
import hashlib
import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT, OUT, SECRET = int(sys.argv[1]), sys.argv[2], sys.argv[3].encode()


class Sink(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        want = "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()
        ok = hmac.compare_digest(want, self.headers.get("X-IVR-Signature", ""))
        with open(OUT, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"signature_ok": ok, "body": json.loads(body)}) + "\n")
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", PORT), Sink).serve_forever()
