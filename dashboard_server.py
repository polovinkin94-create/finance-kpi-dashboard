"""A read-only dashboard bound only to this computer's loopback interface."""
from __future__ import annotations
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if __package__:
    from .finance_kpi import DataError, dashboard_data, drilldown, scope_list
else:
    from finance_kpi import DataError, dashboard_data, drilldown, scope_list

WEB = Path(__file__).resolve().parent/"web"
ASSETS = {"/":("index.html","text/html; charset=utf-8"),"/index.html":("index.html","text/html; charset=utf-8"),
          "/styles.css":("styles.css","text/css; charset=utf-8"),"/dashboard.js":("dashboard.js","text/javascript; charset=utf-8")}


def make_handler(db):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            # No query strings or entity aliases are written to console logs.
            pass
        def reply(self,body,status=200,kind="application/json; charset=utf-8"):
            if kind.startswith("application/json"):
                body=json.dumps(body,separators=(",",":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type",kind)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            # Reject untrusted Host (including DNS rebinding) and never enable CORS.
            host=self.headers.get("Host","")
            if host not in {f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}:
                self.reply({"error":"loopback Host required"},403);return
            url=urlsplit(self.path)
            if url.path in ASSETS and not url.query:
                path,kind=ASSETS[url.path]
                self.reply((WEB/path).read_bytes(),kind=kind);return
            try:
                q=parse_qs(url.query,max_num_fields=8,strict_parsing=True)
                if any(len(v)!=1 for v in q.values()):
                    raise DataError("duplicate query parameter")
                q={k:v[0] for k,v in q.items()}
                if url.path=="/api/scopes" and not q:
                    self.reply(scope_list(db))
                elif url.path=="/api/dashboard" and set(q)=={"entity","period"}:
                    self.reply(dashboard_data(db,q["entity"],q["period"]))
                elif url.path=="/api/drilldown" and {"entity","period","metric"}<=q.keys() and q.keys()<={"entity","period","metric","offset","limit"}:
                    self.reply(drilldown(db,q["entity"],q["period"],q["metric"],int(q.get("offset",0)),int(q.get("limit",50))))
                else:
                    self.reply({"error":"route not found"},404)
            except (DataError,ValueError):
                self.reply({"error":"invalid query or requested scope unavailable"},400)
            except Exception:
                self.reply({"error":"warehouse query failed"},500)
        def do_POST(self):
            self.reply({"error":"read-only server"},405)
    return Handler


def serve(db:Path,port:int):
    if not 1024<=port<=65535:
        raise DataError("choose a nonprivileged local port")
    # Validate warehouse prior to listening.
    scope_list(db)
    with ThreadingHTTPServer(("127.0.0.1",port),make_handler(db)) as server:
        print(f"Read-only local dashboard: http://127.0.0.1:{port}",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
