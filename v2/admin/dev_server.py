#!/usr/bin/env python3
"""Run the admin app locally. Not part of the Lambda, which only contains app/.

  python3 v2/admin/dev_server.py               gallery pages, already logged in
  python3 v2/admin/dev_server.py --signed-out  login page
  python3 v2/admin/dev_server.py --lan         also reachable from a phone on the same Wi-Fi
  python3 v2/admin/dev_server.py --google      real Google login, on this computer only

--google reads {"client_id": "...", "domain": "..."} from local.json next to this file
(not in git) and the client secret from AWS. The Google client must have
http://localhost:8000/auth/callback as a redirect URI.
"""
import argparse
import json
import secrets
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent / "app"))
import auth
import main

USER = "lokaal@example.com"
LOCAL_SETTINGS = Path(__file__).resolve().parent / "local.json"
FAKE_LOGIN = {
    "google_client_id": "local",
    "google_client_secret": "local",
    "allowed_domain": "example.com",
}


def google_login():
    """Settings for the real Google login. The secret stays in memory."""
    try:
        settings = json.loads(LOCAL_SETTINGS.read_text())
        secret = subprocess.run(
            ["aws", "ssm", "get-parameter", "--profile", "recipes", "--region", "eu-central-1",
             "--name", "/artware/admin/google-client-secret", "--with-decryption",
             "--query", "Parameter.Value", "--output", "text"],
            check=True, stdout=subprocess.PIPE, text=True,
        ).stdout.strip()
        return {
            "google_client_id": settings["client_id"],
            "google_client_secret": secret,
            "allowed_domain": settings["domain"],
        }
    except FileNotFoundError as error:
        sys.exit(f"Not found: {error.filename}")
    except subprocess.CalledProcessError:
        sys.exit("Could not read the client secret. Try: aws sso login --profile recipes")


def make_handler(login, signed_in):
    key = secrets.token_bytes(32)  # new on every start, so restarting logs everyone out

    class Handler(BaseHTTPRequestHandler):
        def serve(self):
            config = main.Config(
                base_url=f"http://{self.headers['Host']}",
                photos_url="https://dm0b5n9sfoxwu.cloudfront.net",
                session_key=key,
                **login,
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

        def log_request(self, code="-", size="-"):
            # Without the query string, which holds the login code from Google.
            self.log_message("%s %s %s", self.command, urlsplit(self.path).path, code)

    return Handler


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--signed-out", action="store_true")
    parser.add_argument("--lan", action="store_true")
    parser.add_argument("--google", action="store_true")
    args = parser.parse_args()
    if args.google and (args.lan or args.signed_out):
        parser.error("--google cannot be combined with --lan or --signed-out")
    login = google_login() if args.google else FAKE_LOGIN
    signed_in = not (args.google or args.signed_out)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    print(f"Admin app on http://localhost:{args.port} (Ctrl+C to stop)")
    ThreadingHTTPServer((host, args.port), make_handler(login, signed_in)).serve_forever()
