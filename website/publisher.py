"""Repository-scoped GitHub App. No contributor credentials are sent to GitHub."""
import base64
import hashlib
import html
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import threading
import time
from urllib import error, parse, request
from http.cookies import SimpleCookie

# Only this separate legacy pilot publishes to GitHub. No account is bundled.
_settings = Path(__file__).with_name("pilot-settings.json")
pilot = json.loads(_settings.read_text()) if _settings.is_file() else {
    "owner": 71339, "repo": "example-org/research-pilot",
    "repository_id": 71340, "client": "local-test-client"
}
OWNER = int(pilot["owner"])
REPO = pilot["repo"]
REPO_ID = int(pilot["repository_id"])
CLIENT = pilot["client"]
if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", REPO):
    raise ValueError("Invalid pilot repository")
PERMISSIONS = {"contents": "write", "pull_requests": "write"}
API = "https://api.github.com"
ROOT = "/repos/" + REPO
SETUP = "/publisher/setup"
CALLBACK = "/publisher/registered"
COOKIE = "__Host-swarm-setup"


class Unavailable(Exception):
    """Report only a safe stage and HTTP status. Never log response bodies or URLs."""


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api(path, token=None, body=None, *, method=None, missing=False):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Longevity-Swarm"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = request.Request(API + path, data, headers, method=method)
    try:
        with request.build_opener(NoRedirect).open(req, timeout=12) as res:
            return json.loads(res.read(2_000_000))
    except error.HTTPError as ex:
        if missing and ex.code == 404:
            return None
        raise Unavailable("GitHub HTTP " + str(ex.code)) from None
    except (OSError, ValueError):
        raise Unavailable("GitHub unavailable") from None


def check(condition, message):
    if not condition:
        raise Unavailable(message)


def write_private(file, data):
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, file)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


class Publisher:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.info = self.folder / "app.json"
        self.key = self.folder / "signing.pem"
        self.lock = threading.Lock()
        self.pairs = {}
        self.token = None
        self.renew = 0

    def install_url(self):
        return "https://github.com/apps/" + self.config()["slug"] + "/installations/new"

    def config(self):
        check(self.info.is_file(), "Publisher setup required")
        return json.loads(self.info.read_text())

    def register(self, code):
        check(not self.info.exists(), "Publisher already registered")
        check(re.fullmatch(r"[a-zA-Z0-9_-]{8,160}", code), "Invalid callback")
        app = api("/app-manifests/" + code + "/conversions", body={})
        check(app["owner"]["id"] == OWNER and re.fullmatch(r"[a-z0-9-]+", app["slug"]),
              "Unexpected app owner or name")
        info = dict(id=app["id"], slug=app["slug"], client_id=app.get("client_id") or str(app["id"]))
        write_private(self.key, app["pem"].encode())
        write_private(self.info, json.dumps(info).encode())

    def jwt(self, app):
        now = int(time.time())
        payload = json.dumps(dict(iat=now-60, exp=now+480, iss=app["client_id"])).encode()
        message = b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + b64(payload)
        sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(self.key)],
                             input=message, capture_output=True, timeout=5, check=True)
        return (message + b"." + b64(sig.stdout)).decode()

    def connect(self):
        with self.lock:
            if self.token and time.monotonic() < self.renew:
                return self.token
            app = self.config()
            jwt = self.jwt(app)
            install = api(ROOT + "/installation", jwt)
            check(install["account"]["id"] == OWNER and install["app_id"] == app["id"]
                  and install["repository_selection"] == "selected" and not install.get("suspended_at"),
                  "Select only the public research repository")
            result = api("/app/installations/%d/access_tokens" % install["id"], jwt,
                         dict(repository_ids=[REPO_ID], permissions=PERMISSIONS))
            check(all(result["permissions"].get(k) == v for k, v in PERMISSIONS.items()),
                  "Check the app permissions")
            repos = api("/installation/repositories", result["token"])
            check(repos["total_count"] == 1 and repos["repositories"][0]["id"] == REPO_ID
                  and repos["repositories"][0]["full_name"] == REPO, "Unexpected repository")
            self.token = result["token"]
            self.renew = time.monotonic() + 45 * 60
            return self.token

    def authorize_setup(self, code):
        # Called only after the gateway checked the authenticated owner ID.
        with self.lock:
            check(not self.info.exists(), "Publisher already registered")
            for pair in self.pairs.values():
                if pair["code"] == code and pair["until"] > time.monotonic():
                    pair["authorized"] = True
                    return
            raise ValueError("Unknown or expired browser code")

    def setup(self, handler, origin):
        """Pair the owner's browser once. The signing key never passes through the browser."""
        cookie = SimpleCookie()
        cookie.load(handler.headers.get("Cookie", ""))
        key = cookie[COOKIE].value if COOKIE in cookie else ""
        url = parse.urlsplit(handler.path)
        header = None
        with self.lock:
            now = time.monotonic()
            self.pairs = {k: v for k, v in self.pairs.items() if v["until"] > now}
            if self.info.exists():
                message = ('<p>Registering is complete. Select only <strong>' + REPO +
                           '</strong> for installation.</p><a href="' + self.install_url() +
                           '">Install the publisher on GitHub</a>')
            elif url.path == CALLBACK:
                query = parse.parse_qs(url.query)
                pair = self.pairs.get(key)
                check(pair and pair.get("authorized") and query.get("state") == [pair["state"]],
                      "Incorrect or expired setup session")
                self.register(query.get("code", [""])[0])
                self.pairs.clear()
                handler.send_response(303)
                handler.send_header("Referrer-Policy", "no-referrer")
                handler.send_header("Cache-Control", "no-store")
                handler.send_header("Location", SETUP)
                handler.send_header("Set-Cookie", COOKIE + "=; Secure; HttpOnly; Path=/; Max-Age=0; SameSite=Lax")
                handler.end_headers()
                return
            elif key in self.pairs and self.pairs[key].get("authorized"):
                pair = self.pairs[key]
                manifest = dict(name="Longevity Swarm Publisher", url=origin, public=False,
                                description="Publish approved research drafts for human review.",
                                hook_attributes={"active": False, "url": origin + "/publisher/disabled"},
                                redirect_url=origin + CALLBACK, default_permissions=PERMISSIONS,
                                default_events=[], request_oauth_on_install=False)
                message = ('<p>Use the configured pilot account and repository only.</p>'
                           '<form action="https://github.com/settings/apps/new?state=' + pair["state"] +
                           '" method="post"><input type="hidden" name="manifest" value="' +
                           html.escape(json.dumps(manifest)) + '"><button>Register private GitHub App</button></form>')
            else:
                if key not in self.pairs:
                    check(len(self.pairs) < 100, "Too many setup attempts")
                    key = secrets.token_urlsafe(32)
                    header = COOKIE + "=" + key + "; Secure; HttpOnly; Path=/; Max-Age=1800; SameSite=Lax"
                    self.pairs[key] = dict(code=secrets.token_hex(8), until=now+1800, state=secrets.token_urlsafe(32))
                message = ('<p>Owner setup only. Confirm this browser with the owner’s Swarm session, then refresh.</p>'
                           '<p>Browser code <code>' + self.pairs[key]["code"] + '</code></p>')
        page = ('<!doctype html><meta charset="utf-8"><title>Swarm publisher setup</title>'
                '<link rel="stylesheet" href="/brand.css"><main class="rail"><h1>Swarm publisher</h1>' +
                message + '</main>').encode()
        handler.reply(200, page, "text/html; charset=utf-8", setup=True, cookie=header)

    def receipt_file(self, lease):
        if not re.fullmatch("LSE-[0-9]+", lease):
            raise ValueError("Invalid assignment")
        return self.folder / "receipts" / (lease + ".json")

    def receipt(self, lease):
        path = self.receipt_file(lease)
        return json.loads(path.read_text()) if path.is_file() else None

    def publish(self, b, content, login):
        """One immutable approved blob per lease. Caller serializes publication and release."""
        token = self.connect()
        path = self.receipt_file(b["lease"])
        state = self.receipt(b["lease"])
        digest = hashlib.sha256(content).hexdigest()
        if state:
            if state["digest"] != digest:
                raise ValueError("Different draft already approved for this assignment")
            if "pr" in state:
                return state
        else:
            state = dict(digest=digest, slug=self.config()["slug"],
                         branch="swarm/" + b["id"] + "-" + secrets.token_hex(8))
            write_private(path, json.dumps(state).encode())

        def repo(action, *args, **kwargs):
            return api(ROOT + action, token, *args, **kwargs)

        branch = state["branch"]
        filename = "records/" + b["id"] + ".json"
        ref = repo("/git/ref/heads/" + branch, missing=True)
        if not ref:
            main = repo("/git/ref/heads/main")["object"]["sha"]
            repo("/git/refs", dict(ref="refs/heads/" + branch, sha=main))
        existing = repo("/contents/" + filename + "?ref=" + parse.quote(branch, safe=""), missing=True)
        if not existing:
            repo("/contents/" + filename, dict(message="Submit " + b["id"] + " for review",
                 branch=branch, content=base64.b64encode(content).decode()), method="PUT")
        else:
            check(base64.b64decode(existing["content"]) == content, "Unexpected existing file")
        matches = repo("/pulls?" + parse.urlencode({"head": REPO.split("/")[0]+":"+branch, "state":"all"}))
        check(len(matches) <= 1, "Conflicting pull requests")
        if matches:
            pr = matches[0]
        else:
            body = ("Submitted for review by [" + login + "](https://github.com/" + login + ") "
                    "(verified GitHub ID " + str(b["author"]) + ").\n\n" +
                    b["task"] + " · " + b["id"] + "\n\n"
                    "Published by The Longevity Swarm after contributor approval. Scientific review pending.")
            pr = repo("/pulls", dict(head=branch, base="main", draft=True, title=b["id"]+" · "+b["task"], body=body))
        state["pr"] = pr["number"]
        write_private(path, json.dumps(state).encode())
        return state
