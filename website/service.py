"""Public information, signup and service alerts. Research is served separately."""
import json
import os
import re
import sqlite3
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import landing
import notify
import watch

BASE = Path(__file__).resolve().parent
DATA = Path(os.getenv("LRI_DATA", "/var/data/lri"))
PORT = int(os.getenv("PORT", "8000"))
ORIGIN = os.getenv("RENDER_EXTERNAL_URL", f"http://127.0.0.1:{PORT}").rstrip("/")
LANDING_ORIGIN = "https://longevityswarm.com"


def ready():
    return all((BASE / "www" / name).is_file() for name in
               ("index.html", "security.html", "data-model.html", "landing.js", "film.js"))


class SiteServer(ThreadingHTTPServer):
    # Two browsers loading pages together can exceed the default backlog of five.
    request_queue_size = 64

class Gateway(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def end_headers(self):
        # Render terminates TLS and redirects HTTP before requests reach us.
        host = getattr(self, "headers", {}).get("Host", "").lower().removesuffix(":443")
        if "https://" + host == LANDING_ORIGIN:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        super().end_headers()

    def reply(self,status,payload,mime="application/json"):
        if not isinstance(payload,bytes):payload=json.dumps(payload,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers()
        if self.command!="HEAD":self.wfile.write(payload)
    def do_HEAD(self): self.do_GET()
    def do_GET(self):
        path=self.path.split("?")[0]
        if path == "/version":
            from source_release import report
            return self.reply(200, report("website"))
        if path=="/healthz":
            if ready():
                return self.reply(200, {"status":"ready"})
            return self.reply(503, {"status":"unavailable"})
        if path.startswith("/api/") and path != "/api/early-access":
            return self.reply(410, {"error":"The GitHub pilot has ended."})
        old = path.rstrip("/").removesuffix("/index.html").removesuffix(".html")
        destination = {
            "/start": "https://mcp.longevityswarm.com/start",
            "/swarm-protocol.txt": "https://mcp.longevityswarm.com/swarm-protocol.txt",
            "/swarm-v1.zip": "https://mcp.longevityswarm.com/swarm-v1.zip",
            "/credits-v1.json": "https://mcp.longevityswarm.com/credits-v1.json",
            "/data.json": "https://mcp.longevityswarm.com/data.json",
            "/terms": "https://mcp.longevityswarm.com/terms",
            "/how-it-works.txt": "https://mcp.longevityswarm.com/how-it-works.txt",
            "/join": "https://mcp.longevityswarm.com/welcome",
            "/start.txt": "https://mcp.longevityswarm.com/start",
            "/protocol.txt": "https://mcp.longevityswarm.com/swarm-protocol.txt",
        }.get(old)
        if old in ("/projects","/tasks","/activity","/hearing","/funding","/compare","/research") or old.startswith("/research/"):
            destination = "/"
        if old in ("/notes.json","/research.json"):
            return self.reply(410, {"current_collection":"https://mcp.longevityswarm.com/data.json"})
        if destination:
            self.send_response(302)
            self.send_header("Location",destination)
            self.send_header("Content-Length","0")
            self.end_headers()
            return
        if path=="/":path="/index.html"
        if path in ("/media", "/media/"):path="/media.html"
        if path in ("/security", "/security/"):path="/security.html"
        if path in ("/data-model", "/data-model/"):path="/data-model.html"
        if path.rstrip("/")=="/participate":path="/participate.html"
        if path in ("/about","/about/"):path="/guiding-principles.html"
        if path.rstrip("/") in ("/how-it-works","/guiding-principles"):path=path.rstrip("/")+".html"
        if not re.fullmatch(r"/[a-zA-Z0-9_./-]+",path) or ".." in path or "//" in path:return self.reply(404,{})
        file=BASE/"www"/path[1:]
        if not file.is_file():return self.reply(404,{"error":"not found"})
        if file.suffix==".html":
            page=file.read_bytes()
            for part in ("header","footer","prompt"):
                mark=f"<!--{part}-->".encode()
                if mark in page:
                    page=page.replace(mark,(BASE/"www"/(part+".inc")).read_bytes())
            return self.reply(200,page,"text/html; charset=utf-8")
        if file.suffix==".ico":return self.reply(200,file.read_bytes(),"image/x-icon")
        if file.suffix==".zip":return self.reply(200,file.read_bytes(),"application/zip")
        if file.suffix==".pdf":return self.reply(200,file.read_bytes(),"application/pdf")
        if file.suffix==".m3u8":return self.reply(200,file.read_bytes(),"application/vnd.apple.mpegurl")
        if file.suffix==".ts":return self.reply(200,file.read_bytes(),"video/mp2t")
        if file.suffix==".webp":return self.reply(200,file.read_bytes(),"image/webp")
        if file.suffix==".wav":return self.reply(200,file.read_bytes(),"audio/wav")
        if file.suffix==".mp4":return landing.film(self,file)
        if file.suffix==".jpg":return self.reply(200,file.read_bytes(),"image/jpeg")
        if file.suffix==".png":return self.reply(200,file.read_bytes(),"image/png")
        mime={".vtt":"text/vtt",".json":"application/json",".svg":"image/svg+xml",".js":"text/javascript",".html":"text/html",".css":"text/css",".woff":"font/woff",".woff2":"font/woff2",".txt":"text/plain"}
        return self.reply(200,file.read_bytes(),mime.get(file.suffix,"text/plain")+("; charset=utf-8" if not file.suffix.startswith(".woff") else ""))
    def do_POST(self):
        try:
            n=int(self.headers.get("Content-Length",0))
            if not 0 < n <= 64000 or self.headers.get_content_type() != "application/json":
                return self.reply(400, {"ok":False})
            if self.path == "/api/early-access":
                # Render keeps RENDER_EXTERNAL_URL on the original service hostname.
                if n > 1024 or self.headers.get("Origin") not in (ORIGIN, LANDING_ORIGIN):
                    return self.reply(400, {"ok":False})
                ip=self.headers.get("X-Forwarded-For",self.client_address[0]).split(",")[-1].strip()
                try:
                    body=json.loads(self.rfile.read(n))
                    if not isinstance(body,dict):return self.reply(400,{"ok":False})
                    return self.reply(*landing.submit(DATA,body,ip))
                except (ValueError,RecursionError):
                    return self.reply(400,{"ok":False})
                except (sqlite3.Error,OSError):
                    return self.reply(503,{"ok":False})
            return self.reply(400, {"ok":False})
        except ValueError:
            return self.reply(400, {"ok":False})


def main():
    if not ready():
        raise SystemExit("Website assets missing")
    threading.Thread(target=watch.worker, args=(DATA,), daemon=True).start()
    if landing.confirmations_enabled():
        threading.Thread(target=notify.worker, args=(DATA,), daemon=True).start()
    SiteServer(("0.0.0.0" if os.getenv("RENDER") else "127.0.0.1", PORT), Gateway).serve_forever()


if __name__ == "__main__":
    main()
