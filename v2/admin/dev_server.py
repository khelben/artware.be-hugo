#!/usr/bin/env python3
"""Run the admin app locally. Not part of the Lambda, which only contains app/.

  python3 v2/admin/dev_server.py               gallery pages, already logged in
  python3 v2/admin/dev_server.py --signed-out  login page
  python3 v2/admin/dev_server.py --lan         also reachable from a phone on the same Wi-Fi
"""
import argparse
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent / "app"))
import auth
import main

USER = "lokaal@example.com"


def make_handler(signed_in):
    key = secrets.token_bytes(32)

    class Handler(BaseHTTPRequestHandler):
        def serve(self):
            config = main.Config(
                base_url=f"http://{self.headers['Host']}",
                photos_url="https://dm0b5n9sfoxwu.cloudfront.net",
                google_client_id="local",
                google_client_secret="local",
                session_key=key,
                allowed_domain="example.com",
            )
            cookies = [c for c in self.headers.get("Cookie", "").split("; ") if c]
            if signed_in:
                session = auth.sign(key, "session", {"email": USER}, 3600)
                cookies.append(f"{auth.SESSION_COOKIE}={session}")
            url = urlsplit(self.path)
            result = main.handle({
                "rawPath": url.path,
                "queryStringParameters": dict(parse_qsl(url.query)),
                "cookies": cookies,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "requestContext": {"http": {"method": self.command}},
            }, config)

            body = result["body"].encode()
            self.send_response(result["statusCode"])
            for name, value in result["headers"].items():
                self.send_header(name, value)
            for value in result["cookies"]:
                self.send_header("Set-Cookie", value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = serve

    return Handler


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--signed-out", action="store_true")
    parser.add_argument("--lan", action="store_true")
    args = parser.parse_args()
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    print(f"Admin app on http://localhost:{args.port} (Ctrl+C to stop)")
    ThreadingHTTPServer((host, args.port), make_handler(not args.signed_out)).serve_forever()
