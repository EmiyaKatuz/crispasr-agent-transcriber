"""Local subprocess fixture; never loads models or calls external services."""

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--receipt", required=True)
    parser.add_argument("--close-listener", action="store_true")
    args = parser.parse_args()

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            with Path(args.receipt).open("a", encoding="utf-8") as file:
                file.write(json.dumps({"path": self.path, "bytes": len(body)}) + "\n")
            payload = json.dumps({"status": "ok", "backend": "cohere", "text": "hello"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            if args.close_listener:
                self.server.shutdown()
                self.server.server_close()
                print("closed", flush=True)

        do_GET = respond
        do_POST = respond

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(server.server_port, flush=True)
    server.serve_forever()
    if args.close_listener:
        sys.stdin.read()


if __name__ == "__main__":
    main()
