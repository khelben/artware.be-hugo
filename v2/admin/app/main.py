"""Admin app for the artware.be galleries: one Lambda behind an API Gateway HTTP API."""
import base64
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
    "/upload.js": "text/javascript; charset=utf-8",
    "/logo.png": "image/png",
}
# The only file from elsewhere besides the fonts; the pages also check its hash.
BOOTSTRAP = "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css"
GALLERIES = {"process", "witteklei", "grijzeklei", "zwarteklei", "rodeklei"}
MAX_PHOTOS = 50  # per batch
MAX_ORDER = 2000  # photos in one gallery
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
    storage: object = None  # without it the app is read-only
    environment: str = ""  # shown at the top of every page, e.g. TEST

    def __post_init__(self):
        if len(self.session_key) < 32:
            raise ValueError("The session key must be at least 32 bytes")


def load_config():
    """Read the Lambda settings; the secrets come from SSM Parameter Store."""
    # Part of the Lambda runtime; not needed for local use without AWS.
    import boto3
    from storage import Storage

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
        storage=Storage(
            os.environ["BUCKET"], os.environ["AWS_REGION"], os.environ["DISTRIBUTION_ID"]
        ),
    )


def respond(config, status, body="", content_type="text/plain; charset=utf-8", headers=None, cookies=()):
    bucket_url = config.storage.url if config.storage else ""
    csp = "; ".join([
        "default-src 'none'",
        f"img-src 'self' {config.photos_url} data: blob: {bucket_url}".strip(),
        f"style-src 'self' {BOOTSTRAP} https://fonts.googleapis.com",
        "font-src https://fonts.gstatic.com",
        "script-src 'self'",
        f"connect-src 'self' {bucket_url}".strip(),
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


def json_response(config, status, data=None):
    return respond(config, status, json.dumps(data or {}), "application/json")


def json_body(event):
    body = event.get("body") or ""
    return json.loads(base64.b64decode(body) if event.get("isBase64Encoded") else body)


def fetch_galleries(config):
    if config.storage:
        return config.storage.galleries()
    with urllib.request.urlopen(f"{config.photos_url}/gallery.json", timeout=8) as response:
        return json.load(response)["galleries"]


def start_uploads(event, config):
    try:
        body = json_body(event)
        gallery, count = body["gallery"], body["count"]
    except (KeyError, TypeError, ValueError):
        return json_response(config, 400)
    if not isinstance(gallery, str) or gallery not in GALLERIES or type(count) is not int or not 1 <= count <= MAX_PHOTOS:
        return json_response(config, 400)
    return json_response(config, 200, {"uploads": config.storage.create_uploads(gallery, count)})


def upload_statuses(query, config):
    from storage import UPLOAD_ID

    ids = query.get("ids", "").split(",")
    if len(ids) > MAX_PHOTOS or not all(UPLOAD_ID.fullmatch(i) for i in ids):
        return json_response(config, 400)
    return json_response(config, 200, {"statuses": config.storage.statuses(ids)})


def is_photo(name, photo_id):
    from storage import PHOTO_ID

    return (
        isinstance(name, str) and name in GALLERIES
        and isinstance(photo_id, str) and PHOTO_ID.fullmatch(photo_id) is not None
    )


def change_photo(event, config, user, action):
    try:
        body = json_body(event)
        name, photo_id = body["gallery"], body["id"]
    except (KeyError, TypeError, ValueError):
        return json_response(config, 400)
    if not is_photo(name, photo_id):
        return json_response(config, 400)
    if action == "delete":
        galleries = config.storage.delete(name, photo_id, user)
    else:
        galleries = config.storage.restore(name, photo_id)
        if galleries is None:
            return json_response(config, 404)
    print(f"{action} {name}/{photo_id} by {user}")
    return json_response(config, 200, {"galleries": galleries})


def reorder_photos(event, config, user):
    try:
        body = json_body(event)
        name, ids = body["gallery"], body["ids"]
    except (KeyError, TypeError, ValueError):
        return json_response(config, 400)
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_ORDER or not all(is_photo(name, i) for i in ids):
        return json_response(config, 400)
    if len(set(ids)) != len(ids):
        return json_response(config, 400)
    galleries = config.storage.reorder(name, ids)
    print(f"reorder {name} by {user}")
    return json_response(config, 200, {"galleries": galleries})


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
        content = (STATIC / path[1:]).read_bytes()
        if ASSETS[path].startswith("image/"):
            response = respond(config, 200, base64.b64encode(content).decode(), ASSETS[path], {"cache-control": "max-age=86400"})
            return {**response, "isBase64Encoded": True}
        return respond(config, 200, content.decode(), ASSETS[path], {"cache-control": "no-cache"})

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
            return page(
                config, "app.html", user=user, photos_url=config.photos_url,
                environment=config.environment, can_edit="yes" if config.storage else "",
            )
        return page(config, "login.html", message=LOGIN_MESSAGES.get(query.get("login"), ""))

    if path.startswith("/api/") and not user:
        return json_response(config, 401)

    if route == "POST /api/uploads" and config.storage:
        return start_uploads(event, config)

    if route == "GET /api/uploads" and config.storage:
        return upload_statuses(query, config)

    if route == "POST /api/order" and config.storage:
        return reorder_photos(event, config, user)

    if route in ("POST /api/delete", "POST /api/restore") and config.storage:
        return change_photo(event, config, user, path.rpartition("/")[2])

    if route == "GET /api/deleted" and config.storage:
        if query.get("gallery") not in GALLERIES:
            return json_response(config, 400)
        return json_response(config, 200, {"photos": config.storage.deleted(query["gallery"])})

    if route == "GET /api/galleries":
        try:
            galleries = fetch_galleries(config)
        except (OSError, KeyError, ValueError) as error:
            print(f"Could not read gallery.json: {error!r}")
            return json_response(config, 502)
        return json_response(config, 200, {"galleries": galleries})

    return respond(config, 404, "Not found")


_config = None


def handler(event, context):
    global _config
    if _config is None:
        _config = load_config()
    return handle(event, _config)
