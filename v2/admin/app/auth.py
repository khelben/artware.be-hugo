"""Google login and signed session cookies, using only the standard library."""
import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}

# The __Host- prefix makes browsers require HTTPS and tie the cookie to this exact host.
SESSION_COOKIE = "__Host-session"
LOGIN_COOKIE = "__Host-login"
SESSION_SECONDS = 7 * 24 * 3600
LOGIN_SECONDS = 10 * 60


class LoginError(Exception):
    """Login refused. The code selects the message shown to the user."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _b64encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(key, purpose, body):
    return _b64encode(hmac.new(key, f"{purpose}.{body}".encode(), hashlib.sha256).digest())


def sign(key, purpose, data, seconds):
    """The purpose keeps a login cookie from being accepted as a session."""
    body = _b64encode(json.dumps({**data, "exp": int(time.time()) + seconds}).encode())
    return f"{body}.{_signature(key, purpose, body)}"


def unsign(key, purpose, value):
    """Return the signed data, or None if it is missing, altered or expired."""
    body, _, signature = (value or "").partition(".")
    expected = _signature(key, purpose, body)
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        return None
    data = json.loads(_b64decode(body))
    return data if data["exp"] > time.time() else None


def cookie(name, value, seconds):
    return f"{name}={value}; Path=/; Max-Age={seconds}; Secure; HttpOnly; SameSite=Lax"


def redirect_uri(config):
    return f"{config.base_url}/auth/callback"


def start_login(config):
    """Return the Google URL to send the browser to, and the cookie to set."""
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    url = GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": config.google_client_id,
        "redirect_uri": redirect_uri(config),
        "response_type": "code",
        "scope": "openid email",
        "state": state,
        "nonce": nonce,
        "hd": config.allowed_domain,
        "prompt": "select_account",
    })
    signed = sign(config.session_key, "login", {"state": state, "nonce": nonce}, LOGIN_SECONDS)
    return url, cookie(LOGIN_COOKIE, signed, LOGIN_SECONDS)


def fetch_id_token(config, code):
    body = urllib.parse.urlencode({
        "code": code,
        "client_id": config.google_client_id,
        "client_secret": config.google_client_secret,
        "redirect_uri": redirect_uri(config),
        "grant_type": "authorization_code",
    }).encode()
    try:
        with urllib.request.urlopen(GOOGLE_TOKEN_URL, data=body, timeout=8) as response:
            return json.load(response)["id_token"]
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as error:
        raise LoginError("failed", f"token request: {error!r}") from error


def finish_login(config, query, login_cookie, fetch=fetch_id_token):
    """Check Google's answer and return the email address.

    Everyone in the Google Workspace domain has access; nobody else does.
    """
    login = unsign(config.session_key, "login", login_cookie)
    if not login or not hmac.compare_digest(query.get("state", "").encode(), login["state"].encode()):
        raise LoginError("expired")
    if query.get("error") == "access_denied":
        raise LoginError("cancelled")
    if "code" not in query:
        raise LoginError("failed", "no code")

    # The token comes straight from Google over HTTPS, so OpenID Connect allows
    # relying on that connection instead of verifying the token's signature.
    try:
        claims = json.loads(_b64decode(fetch(config, query["code"]).split(".")[1]))
    except (IndexError, ValueError) as error:
        raise LoginError("failed", "unreadable token") from error

    if (
        claims.get("iss") not in GOOGLE_ISSUERS
        or claims.get("aud") != config.google_client_id
        or claims.get("nonce") != login["nonce"]
        or claims.get("exp", 0) < time.time()
    ):
        raise LoginError("failed", "unexpected claims")

    email = claims.get("email", "")
    # "hd" is set by Google for Workspace accounts only. The email address alone
    # proves nothing: a private Google account can use an address in any domain.
    if not email or claims.get("hd") != config.allowed_domain or claims.get("email_verified") is not True:
        raise LoginError("denied")
    return email.lower()
