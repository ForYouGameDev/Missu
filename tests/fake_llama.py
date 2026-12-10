"""Stand-in for llama-server in tests: holds N MB of real RAM, answers /health (503 while 'loading', then 200). usage: fake_llama.py PORT MB"""
import sys, time, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
port, mb = int(sys.argv[1]), int(sys.argv[2])
buf = bytearray(mb * 1024 * 1024)
for i in range(0, len(buf), 4096): buf[i] = 1          # touch every page so it is really resident
ready = time.time() + 0.6
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        ok = time.time() >= ready
        self.send_response(200 if ok else 503); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
HTTPServer(("127.0.0.1", port), H).serve_forever()
