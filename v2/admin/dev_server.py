#!/usr/bin/env python3
"""Run the admin app locally. Not part of the Lambda, which only contains app/.

  python3 v2/admin/dev_server.py               gallery pages, already logged in
  python3 v2/admin/dev_server.py --signed-out  login page
  python3 v2/admin/dev_server.py --lan         also reachable from a phone on the same Wi-Fi
  python3 v2/admin/dev_server.py --google      real Google login, on this computer only
  v2/.venv/bin/python v2/admin/dev_server.py --test --lan
                                               adding and deleting photos, in the test environment on AWS

--test can be combined with the others. It never touches the live galleries. To see the
test photos on a local copy of the website, use the hugo command that it prints.

--google reads {"client_id": "...", "domain": "..."} from local.json next to this file
(not in git) and the client secret from AWS. The Google client must have
http://localhost:8000/auth/callback as a redirect URI.
"""
import base64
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
LIVE_PHOTOS_URL = "https://photos.artware.be"
REGION = "eu-central-1"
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
            ["aws", "ssm", "get-parameter", "--profile", "recipes", "--region", REGION,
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


def test_environment():
    """Settings for the test bucket, looked up in AWS."""
    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        sys.exit("--test needs boto3; see v2/requirements-dev.txt and use v2/.venv/bin/python")
    from storage import Storage

    session = boto3.Session(profile_name="recipes", region_name=REGION)
    try:
        stack = session.client("cloudformation").describe_stacks(StackName="ArtwareStorageTest")["Stacks"][0]
    except (BotoCoreError, ClientError) as error:
        sys.exit(f"Could not reach the test environment: {error}\nTry: aws sso login --profile recipes")
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
    return {
        "photos_url": outputs["PhotoBaseUrl"],
        "storage": Storage(outputs["BucketName"], REGION, outputs["DistributionId"], session),
        "environment": "TEST",
    }


def make_handler(login, photos, signed_in):
    key = secrets.token_bytes(32)  # new on every start, so restarting logs everyone out

    class Handler(BaseHTTPRequestHandler):
        def serve(self):
            config = main.Config(
                base_url=f"http://{self.headers['Host']}",
                session_key=key,
                **login,
                **photos,
            )
            cookies = [c for c in self.headers.get("Cookie", "").split("; ") if c]
            if signed_in:
                session = auth.sign(key, "session", {"email": USER}, 3600)
                cookies.append(f"{auth.SESSION_COOKIE}={session}")
            url = urlsplit(self.path)
            request_body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            result = main.handle({
                "rawPath": url.path,
                "queryStringParameters": dict(parse_qsl(url.query)),
                "cookies": cookies,
                "body": request_body,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "requestContext": {"http": {"method": self.command}},
            }, config)

            body = result["body"].encode()
            if result.get("isBase64Encoded"):
                body = base64.b64decode(body)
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
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    if args.google and (args.lan or args.signed_out):
        parser.error("--google cannot be combined with --lan or --signed-out")
    login = google_login() if args.google else FAKE_LOGIN
    photos = test_environment() if args.test else {"photos_url": LIVE_PHOTOS_URL}
    signed_in = not (args.google or args.signed_out)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    print(f"Admin app on http://localhost:{args.port} (Ctrl+C to stop)")
    if args.test:
        print(f"Website with the test photos: HUGO_PARAMS_PHOTOSURL={photos['photos_url']} hugo server")
    ThreadingHTTPServer((host, args.port), make_handler(login, photos, signed_in)).serve_forever()
