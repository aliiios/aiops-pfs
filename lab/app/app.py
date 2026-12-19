from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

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

        with lock:
            requests += 1

        if self.path == "/":
            self.respond(200, "AIOps Lab Application")
        else:
            self.respond(404, "Not found")


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
