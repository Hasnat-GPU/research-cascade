"""Local stand-in for the Supabase API gateway: one address for Auth and PostgREST.

/auth/v1/* -> Supabase Auth (GoTrue), /rest/v1/* -> PostgREST. Local tests only.
Realtime is not provided; the web app falls back to polling the controller.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROUTES = {"/auth/v1": "http://auth:9999", "/rest/v1": "http://rest:3000"}
CORS = {"Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "authorization, apikey, content-type, accept, accept-profile, "
                                        "content-profile, prefer, range, x-client-info, x-supabase-api-version",
        "Access-Control-Expose-Headers": "content-range"}
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "host", "server", "date"}


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, headers, body):
        self.send_response(status)
        for key, value in headers:
            if key.lower() not in HOP and not key.lower().startswith("access-control-"):
                self.send_header(key, value)
        for key, value in CORS.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.reply(204, [], b"")

    def forward(self):
        prefix = next((p for p in ROUTES if self.path.startswith(p + "/") or self.path.split("?")[0] == p), None)
        if prefix is None:
            return self.reply(404, [("Content-Type", "application/json")], b'{"error":"not found"}')
        size = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(size) if size else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        request = Request(ROUTES[prefix] + self.path[len(prefix):], data=body, headers=headers, method=self.command)
        try:
            with urlopen(request, timeout=15) as response:
                self.reply(response.status, response.getheaders(), response.read())
        except HTTPError as error:
            self.reply(error.code, error.headers.items(), error.read())

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = forward

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
