"""Admin app for the artware.be galleries: one Lambda behind an API Gateway HTTP API."""
import json
import os
import urllib.request
from dataclasses import dataclass
from html import escape
from pathlib import Path

import auth

STATIC = Path(__file__).resolve().parent / "static"
ASSETS = {
    "/app.css": "text/css; charset=utf-8",
    "/app.js": "text/javascript; charset=utf-8",
}
LOGIN_MESSAGES = {
    "denied": "Dit account heeft geen toegang. Kies een ander account.",
    "cancelled": "Het aanmelden is geannuleerd.",
    "expired": "Het aanmelden duurde te lang. Probeer het opnieuw.",
    "failed": "Het aanmelden is niet gelukt. Probeer het opnieuw.",
}


@dataclass(frozen=True)
class Config:
    base_url: str
    photos_url: str
    google_client_id: str
    google_client_secret: str
    session_key: bytes
    allowed_domain: str

    def __post_init__(self):
        if len(self.session_key) < 32:
            raise ValueError("The session key must be at least 32 bytes")


def load_config():
    """Read the Lambda settings; the secrets come from SSM Parameter Store."""
    import boto3  # part of the Lambda runtime, not needed locally

    names = [os.environ["GOOGLE_CLIENT_SECRET_PARAM"], os.environ["SESSION_KEY_PARAM"]]
    found = boto3.client("ssm").get_parameters(Names=names, WithDecryption=True)["Parameters"]
    secret = {p["Name"]: p["Value"] for p in found}
    return Config(
        base_url=os.environ["BASE_URL"],
        photos_url=os.environ["PHOTOS_URL"],
        google_client_id=os.environ["GOOGLE_CLIENT_ID"],
        google_client_secret=secret[names[0]],
        session_key=secret[names[1]].encode(),
        allowed_domain=os.environ["ALLOWED_DOMAIN"],
    )


def respond(config, status, body="", content_type="text/plain; charset=utf-8", headers=None, cookies=()):
    csp = "; ".join([
        "default-src 'none'",
        f"img-src {config.photos_url} data:",
        "style-src 'self' https://fonts.googleapis.com",
        "font-src https://fonts.gstatic.com",
        "script-src 'self'",
        "connect-src 'self'",
        "form-action 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ])
    return {
        "statusCode": status,
        "headers": {
            "content-type": content_type,
            "cache-control": "no-store",
            "content-security-policy": csp,
            "referrer-policy": "same-origin",
            "strict-transport-security": "max-age=31536000",
            "x-content-type-options": "nosniff",
            **(headers or {}),
        },
        "cookies": list(cookies),
        "body": body,
    }


def redirect(config, location, cookies=()):
    return respond(config, 303, headers={"location": location}, cookies=cookies)


def page(config, name, **values):
    html = (STATIC / name).read_text(encoding="utf-8")
    for key, value in values.items():
        html = html.replace("{{" + key + "}}", escape(value))
    return respond(config, 200, html, "text/html; charset=utf-8")


def fetch_galleries(config):
    with urllib.request.urlopen(f"{config.photos_url}/gallery.json", timeout=8) as response:
        return json.load(response)["galleries"]


def current_user(config, cookies):
    session = auth.unsign(config.session_key, "session", cookies.get(auth.SESSION_COOKIE))
    return session["email"] if session else None


def handle(event, config):
    method = event["requestContext"]["http"]["method"]
    path = event["rawPath"]
    query = event.get("queryStringParameters") or {}
    cookies = dict(c.strip().split("=", 1) for c in event.get("cookies") or [] if "=" in c)
    route = f"{method} {path}"

    # Other websites must not be able to submit actions on the user's behalf.
    if method not in ("GET", "HEAD") and event["headers"].get("origin") != config.base_url:
        return respond(config, 403, "Forbidden")

    if method == "GET" and path in ASSETS:
        body = (STATIC / path[1:]).read_text(encoding="utf-8")
        return respond(config, 200, body, ASSETS[path], {"cache-control": "no-cache"})

    if route == "GET /login":
        url, login_cookie = auth.start_login(config)
        return redirect(config, url, [login_cookie])

    if route == "GET /auth/callback":
        clear_login = auth.cookie(auth.LOGIN_COOKIE, "", 0)
        try:
            email = auth.finish_login(config, query, cookies.get(auth.LOGIN_COOKIE))
        except auth.LoginError as error:
            print(f"Login refused: {error}")
            return redirect(config, f"/?login={error.code}", [clear_login])
        session = auth.sign(config.session_key, "session", {"email": email}, auth.SESSION_SECONDS)
        return redirect(
            config, "/", [clear_login, auth.cookie(auth.SESSION_COOKIE, session, auth.SESSION_SECONDS)]
        )

    if route == "POST /logout":
        return redirect(config, "/", [auth.cookie(auth.SESSION_COOKIE, "", 0)])

    user = current_user(config, cookies)

    if route == "GET /":
        if user:
            return page(config, "app.html", user=user, photos_url=config.photos_url)
        return page(config, "login.html", message=LOGIN_MESSAGES.get(query.get("login"), ""))

    if route == "GET /api/galleries":
        if not user:
            return respond(config, 401, "{}", "application/json")
        try:
            galleries = fetch_galleries(config)
        except (OSError, KeyError, ValueError) as error:
            print(f"Could not read gallery.json: {error!r}")
            return respond(config, 502, "{}", "application/json")
        return respond(config, 200, json.dumps({"galleries": galleries}), "application/json")

    return respond(config, 404, "Not found")


_config = None


def handler(event, context):
    global _config
    if _config is None:
        _config = load_config()
    return handle(event, _config)
