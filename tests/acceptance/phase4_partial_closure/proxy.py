# ruff: noqa
import http.server
import httpx


class H(http.server.BaseHTTPRequestHandler):
    def _go(self):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n) if n else None
        path = (
            self.path[len("/rest/v1") :]
            if self.path.startswith("/rest/v1")
            else self.path
        )
        h = {
            k: v
            for k, v in self.headers.items()
            if k.lower() not in ("host", "content-length")
        }
        r = httpx.request(
            self.command,
            "http://127.0.0.1:3111" + path,
            content=body,
            headers=h,
            timeout=30,
        )
        self.send_response(r.status_code)
        for k, v in r.headers.items():
            if k.lower() not in (
                "transfer-encoding",
                "content-encoding",
                "content-length",
                "connection",
            ):
                self.send_header(k, v)
        self.send_header("content-length", str(len(r.content)))
        self.end_headers()
        self.wfile.write(r.content)

    do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = _go

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", 3112), H).serve_forever()
