import dataclasses
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import auth
import main

CONFIG = main.Config(
    base_url="https://admin.test",
    photos_url="https://photos.test",
    google_client_id="client",
    google_client_secret="secret",
    session_key=b"k" * 32,
    allowed_domain="example.com",
)


def request(path, method="GET", cookies=(), query=None, origin=None, config=CONFIG, body=None):
    return main.handle({
        "rawPath": path,
        "queryStringParameters": query,
        "cookies": list(cookies),
        "headers": {"origin": origin} if origin else {},
        "body": body,
        "requestContext": {"http": {"method": method}},
    }, config)


def session_for(email, seconds=60, key=CONFIG.session_key, purpose="session"):
    return f"{auth.SESSION_COOKIE}={auth.sign(key, purpose, {'email': email}, seconds)}"


class LoginTest(unittest.TestCase):
    def callback(self, claims=None, query=None, cookies=None):
        """Go through the whole login with a simulated answer from Google."""
        start = request("/login")
        sent = {k: v[0] for k, v in parse_qs(urlsplit(start["headers"]["location"]).query).items()}
        token = {
            "iss": "https://accounts.google.com", "aud": "client", "nonce": sent["nonce"],
            "exp": time.time() + 60, "email": "An@example.com", "email_verified": True,
            "hd": "example.com", **(claims or {}),
        }
        id_token = f"header.{auth._b64encode(json.dumps(token).encode())}.signature"
        login_cookie = start["cookies"][0].split(";")[0]
        with mock.patch.object(auth.finish_login, "__defaults__", (lambda config, code: id_token,)), \
                mock.patch("builtins.print"):
            return request(
                "/auth/callback",
                query={"state": sent["state"], "code": "abc", **(query or {})},
                cookies=[login_cookie] if cookies is None else cookies,
            )

    def assert_refused(self, response, code):
        self.assertEqual(response["headers"]["location"], f"/?login={code}")
        self.assertFalse([c for c in response["cookies"] if c.startswith(auth.SESSION_COOKIE)])

    def test_allowed_user_gets_a_working_session(self):
        response = self.callback()
        self.assertEqual(response["headers"]["location"], "/")
        session = next(c for c in response["cookies"] if c.startswith(auth.SESSION_COOKIE))
        for flag in ("Secure", "HttpOnly", "SameSite=Lax"):
            self.assertIn(flag, session)
        self.assertIn("an@example.com", request("/", cookies=[session.split(";")[0]])["body"])

    def test_accounts_without_access_are_refused(self):
        for claims in (
            {"email": ""},
            {"email_verified": False},
            {"hd": "elsewhere.com"},
            {"hd": None},
        ):
            with self.subTest(claims):
                self.assert_refused(self.callback(claims), "denied")

    def test_tokens_not_meant_for_this_login_are_refused(self):
        for claims in ({"aud": "x"}, {"iss": "https://evil.test"}, {"nonce": "x"}, {"exp": 1}):
            with self.subTest(claims):
                self.assert_refused(self.callback(claims), "failed")

    def test_wrong_state_missing_cookie_and_cancel(self):
        self.assert_refused(self.callback(query={"state": "x"}), "expired")
        self.assert_refused(self.callback(cookies=[]), "expired")
        self.assert_refused(self.callback(query={"error": "access_denied"}), "cancelled")


class SessionTest(unittest.TestCase):
    def status(self, *cookies, config=CONFIG):
        with mock.patch.object(main, "fetch_galleries", return_value={"process": []}):
            return request("/api/galleries", cookies=cookies, config=config)["statusCode"]

    def test_only_valid_sessions_reach_the_galleries(self):
        good = session_for("an@example.com")
        self.assertEqual(self.status(good), 200)
        self.assertEqual(self.status(), 401)
        self.assertEqual(self.status(f"{auth.SESSION_COOKIE}=rubbish"), 401)
        self.assertEqual(self.status(f"{auth.SESSION_COOKIE}=é.é"), 401)
        self.assertEqual(self.status(good[:-2] + "xx"), 401)
        self.assertEqual(self.status(session_for("an@example.com", seconds=-1)), 401)
        self.assertEqual(self.status(session_for("an@example.com", key=b"x" * 32)), 401)
        self.assertEqual(self.status(session_for("an@example.com", purpose="login")), 401)


class PageTest(unittest.TestCase):
    def test_signed_out_visitors_see_only_the_login_page(self):
        body = request("/")["body"]
        self.assertIn("Aanmelden met Google", body)
        self.assertNotIn("app.js", body)

    def test_login_message_never_echoes_the_address(self):
        self.assertIn("geen toegang", request("/", query={"login": "denied"})["body"])
        self.assertNotIn("<script>", request("/", query={"login": "<script>"})["body"])

    def test_actions_from_other_websites_are_refused(self):
        self.assertEqual(request("/logout", "POST")["statusCode"], 403)
        self.assertEqual(request("/logout", "POST", origin="https://evil.test")["statusCode"], 403)
        self.assertEqual(request("/logout", "POST", origin=CONFIG.base_url)["statusCode"], 303)

    def test_unknown_paths_and_unreachable_photos(self):
        self.assertEqual(request("/../auth.py")["statusCode"], 404)
        with mock.patch.object(main, "fetch_galleries", side_effect=OSError), mock.patch("builtins.print"):
            response = request("/api/galleries", cookies=[session_for("an@example.com")])
        self.assertEqual(response["statusCode"], 502)


class UploadTest(unittest.TestCase):
    def setUp(self):
        import boto3
        import storage

        session = boto3.Session(aws_access_key_id="x", aws_secret_access_key="x")
        self.storage = storage.Storage("bucket", "eu-central-1", session)
        self.config = dataclasses.replace(CONFIG, storage=self.storage)

    def start(self, body, signed_in=True, origin=CONFIG.base_url):
        cookies = [session_for("an@example.com")] if signed_in else []
        return request("/api/uploads", "POST", cookies, origin=origin, config=self.config, body=body)

    def test_links_accept_one_photo_in_the_chosen_gallery(self):
        response = self.start(json.dumps({"gallery": "witteklei", "count": 3}))
        uploads = json.loads(response["body"])["uploads"]
        ids = [u["id"] for u in uploads]
        self.assertEqual(ids, sorted(set(ids)))
        for upload in uploads:
            self.assertEqual(upload["url"], "https://bucket.s3.eu-central-1.amazonaws.com/")
            self.assertEqual(upload["fields"]["key"], f"uploads/witteklei/{upload['id']}")
            policy = json.loads(auth._b64decode(upload["fields"]["policy"].rstrip("=")))
            self.assertIn(["content-length-range", 1, 40 * 1024 * 1024], policy["conditions"])
        self.assertIn(self.storage.url, response["headers"]["content-security-policy"])

    def test_invalid_requests(self):
        for body in (
            None, "x", "[]", "{}", '{"gallery": "other", "count": 1}', '{"gallery": [], "count": 1}',
            '{"gallery": "process", "count": 0}', '{"gallery": "process", "count": 51}',
            '{"gallery": "process", "count": true}',
        ):
            with self.subTest(body):
                self.assertEqual(self.start(body)["statusCode"], 400)

    def test_only_signed_in_users_of_this_site(self):
        body = '{"gallery": "process", "count": 1}'
        self.assertEqual(self.start(body, signed_in=False)["statusCode"], 401)
        self.assertEqual(self.start(body, origin="https://evil.test")["statusCode"], 403)

    def test_statuses(self):
        import storage

        ids = storage.new_ids(2)
        cookies = [session_for("an@example.com")]
        with mock.patch.object(self.storage, "_status", return_value={"state": "done"}):
            good = request("/api/uploads", cookies=cookies, query={"ids": ",".join(ids)}, config=self.config)
        self.assertEqual(json.loads(good["body"])["statuses"], {i: {"state": "done"} for i in ids})
        for bad in ({}, {"ids": "../gallery"}, {"ids": ",".join(ids * 30)}):
            response = request("/api/uploads", cookies=cookies, query=bad, config=self.config)
            self.assertEqual(response["statusCode"], 400)


if __name__ == "__main__":
    unittest.main()
