"""Backoff test: a local server answers 429 (with Retry-After) twice, then 200. Run: ./venv/bin/python tests/test_http_backoff.py"""
import http.server, threading, time, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from storm_ingest import http as shttp
hits = {"n": 0}
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        hits["n"] += 1
        if hits["n"] <= 2:
            self.send_response(429); self.send_header("Retry-After", "1"); self.end_headers(); return
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
t0 = time.monotonic()
r = shttp.get(f"http://127.0.0.1:{srv.server_port}/x")
dt = time.monotonic() - t0
assert r.status_code == 200 and hits["n"] == 3 and dt >= 2.0, (r.status_code, hits, dt)
print(f"429 backoff OK: 3 requests, final 200, {dt:.1f}s elapsed (honoured Retry-After)")
# rate limiting: two requests to the same host are spaced >= HOST_MIN_INTERVAL
from storm_ingest import config
config.HOST_MIN_INTERVAL["127.0.0.1:%d" % srv.server_port] = 1.0
t0 = time.monotonic(); shttp.get(f"http://127.0.0.1:{srv.server_port}/a"); shttp.get(f"http://127.0.0.1:{srv.server_port}/b")
assert time.monotonic() - t0 >= 1.0
print("per-host rate limit OK")
