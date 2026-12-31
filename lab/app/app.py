from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

try:
    from . import fault
except ImportError:
    import fault


requests = 0
errors = 0
lock = Lock()


class Handler(BaseHTTPRequestHandler):

    def respond(self, status, body, content_type="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        global requests, errors

        if self.path == "/health":
            if fault.active():
                self.respond(503, "Temporarily unavailable")
            else:
                self.respond(200, "Healthy")
            return

        if self.path == "/metrics":
            with lock:
                body = (
                    "# TYPE app_requests_total counter\n"
                    f"app_requests_total {requests}\n"
                    "# TYPE app_errors_total counter\n"
                    f"app_errors_total {errors}\n"
                )
            self.respond(200, body)
            return

        status = 503 if fault.active() else (200 if self.path == "/" else 404)
        with lock:
            requests += 1
            if 500 <= status < 600:
                errors += 1

        self.respond(status, "AIOps Lab Application" if status == 200 else
                     "Temporarily unavailable" if status == 503 else "Not found")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
