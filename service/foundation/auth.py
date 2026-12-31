"""One participant may connect several apps. Browser approval is independent of MCP."""

import asyncio
import logging
import secrets
import time

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthToken

from foundation.domains import PUBLIC, endpoint
from foundation.getting_started import guide, smtp_transport
from foundation.callbacks import fingerprint
from foundation.clients import RegisteredClient, app_key, return_address, valid_callback


def now():
    return int(time.time())


def secret():
    return secrets.token_urlsafe(32)


BROWSER_COOKIE_TTL = 30 * 86400
# Bound short-lived sign-ins separately from installed clients. Allow room for
# 100 invitees to pause at the same time, including one restart per person.
MAX_PENDING = 200
# A registration precedes member identification. Never spend replacement
# capacity on installed clients, nor evict a shared client with a live grant.
RETAIN_CLIENTS = 200


def registration_room(db):
    pending = db.run(
        "SELECT count(until_at) FROM private_beta WHERE kind='client'"
    ).fetchone()[0]
    return pending < MAX_PENDING


def retire_unused(db):
    """Only an authenticated exchange can retire a superseded installation."""
    count = db.run(
        "SELECT count(*) FROM private_beta WHERE kind='client' AND until_at IS NULL"
    ).fetchone()[0]
    if count <= RETAIN_CLIENTS:
        return
    protected = {row["client"] for kind in ("grant", "ticket", "code")
                 for row in db.all(kind).values()}
    for (ident,) in db.run(
        "SELECT id FROM private_beta WHERE kind='client' AND until_at IS NULL ORDER BY seq"
    ).fetchall():
        if ident not in protected:
            db.drop("client", ident)
            count -= 1
            if count <= RETAIN_CLIENTS:
                return


def revoke(db, member, app=None):
    for kind in ("grant", "code", "ticket", "draft", "visit", "seen", "browser", "disconnect"):
        for ident, value in db.all(kind).items():
            if value.get("member") == member and (
                app is None or value.get("app") == app
            ):
                db.drop(kind, ident)


class Access:
    def __init__(self, store, ttl):
        self.store, self.ttl = store, ttl
        self.resource = endpoint(store.public_origin)
        self.send_guide = smtp_transport() if store.public_origin == PUBLIC and not store.local else None
        self.pending_guides = set()

    async def _deliver_guide(self, to, app):
        try:
            await asyncio.to_thread(self.send_guide, to, guide(app))
        except Exception:
            # Do not write recipient, provider response or credentials into logs.
            logging.getLogger(__name__).warning("Swarm getting-started email failed for %s", app)

    async def register_client(self, client_info):
        if not client_info.redirect_uris or not all(map(valid_callback, client_info.redirect_uris)):
            raise RegistrationError(error="invalid_redirect_uri",
                                    error_description="Use an HTTPS or local loopback callback without credentials or a fragment.")
        if len(client_info.model_dump_json()) > 8192:
            raise RegistrationError(error="invalid_client_metadata", error_description="Client metadata too large")
        with self.store.tx() as db:
            if not db.get("client", client_info.client_id) and registration_room(db):
                db.put(
                    "client",
                    client_info.client_id,
                    client_info.model_dump(mode="json", exclude_none=True),
                    now() + 3600,
                )
                return
        # Frozen SDK exceptions cannot pass through contextlib's traceback update.
        raise RegistrationError(
            error="invalid_client_metadata",
            error_description="Too many connections in progress. Try again later.",
        )

    async def get_client(self, client_id):
        with self.store.tx() as db:
            x = db.get("client", client_id)
            return RegisteredClient.model_validate(x) if x else None

    async def authorize(self, client, params):
        app = app_key(client, params.redirect_uri)
        if (
            not valid_callback(params.redirect_uri)
            or params.resource not in (None, self.resource, self.resource + "/")
            or set(params.scopes or []) - {"swarm"}
        ):
            raise AuthorizeError(
                error="invalid_request", error_description="Unavailable connection"
            )
        with self.store.tx() as db:
            if len(db.all("ticket")) < MAX_PENDING:
                ticket = secrets.token_hex(24)
                db.put(
                    "ticket",
                    ticket,
                    {
                        "app": app,
                        "client": client.client_id,
                        "params": params.model_dump(mode="json"),
                    },
                    now() + 600,
                )
                return self.store.public_origin + "/pair/" + ticket
        # SDK exceptions are frozen. Let the transaction close before raising.
        raise AuthorizeError(
            error="invalid_request",
            error_description="Too many sign-ins in progress. Wait ten minutes and choose Connect again.",
        )

    def finish(self, db, ticket, entry, member):
        p = entry["params"]
        db.drop("ticket", ticket)
        code = secret()
        db.put(
            "code",
            fingerprint(code),
            {
                "member": member,
                "terms": entry.get("terms", ""),
                "app": entry["app"],
                "client": entry["client"],
                "params": p,
                "verified_email": bool(entry.get("verified_browser") and not entry.get("pending_claim")),
                "expires": now() + 90,
            },
            now() + 90,
        )
        return construct_redirect_uri(
            p["redirect_uri"], code=code, state=p.get("state")
        )

    async def load_authorization_code(self, client, authorization_code):
        with self.store.tx() as db:
            x = db.get("code", fingerprint(authorization_code))
            if x and x["client"] == client.client_id:
                p = x["params"]
                return AuthorizationCode(
                    code=authorization_code,
                    client_id=x["client"],
                    code_challenge=p["code_challenge"],
                    redirect_uri=p["redirect_uri"],
                    redirect_uri_provided_explicitly=p[
                        "redirect_uri_provided_explicitly"
                    ],
                    expires_at=x["expires"],
                    scopes=["swarm"],
                    resource=self.resource,
                    subject=x["member"],
                )

    def issue(self, db, client, x):
        member, app = x["member"], x["app"]
        if not db.get("member", member):
            raise TokenError(error="invalid_grant")
        a, b = secret(), secret()
        ttl = self.ttl
        db.put(
            "grant",
            member + "/" + app,
            {
                "member": member,
                "app": app,
                "client": client.client_id,
                "terms": x.get("terms", ""),
                "callback_origin": x.get("callback_origin") or return_address(x),
                "access": fingerprint(a),
                "refresh": fingerprint(b),
                "expires": now() + ttl,
            },
        )
        return OAuthToken(
            access_token=a,
            refresh_token=b,
            token_type="Bearer",
            expires_in=ttl,
            scope="swarm",
        )

    async def exchange_authorization_code(self, client, authorization_code):
        with self.store.tx() as db:
            i = fingerprint(authorization_code.code)
            x = db.get("code", i)
            if not x or x["client"] != client.client_id:
                raise TokenError(error="invalid_grant")
            db.drop("code", i)
            db.put("client", client.client_id, client.model_dump(mode="json", exclude_none=True))
            token = self.issue(db, client, x)
            from foundation.participation_stats import observe
            observe(db, x["member"], now(), "connected")
            retire_unused(db)
            # Claim once per member and app, in the transaction issuing the grant.
            # Never send on a code request, an invitation claim or a token refresh.
            to = None
            if self.send_guide and x.get("verified_email"):
                key = "guide/" + x["app"] + "/" + x["member"]
                if not db.get("joined", key):
                    to = db.get("mailbox", x["member"])
                    if to:
                        db.put("joined", key, True)
        if to:
            task = asyncio.create_task(self._deliver_guide(to, x["app"]))
            self.pending_guides.add(task)
            task.add_done_callback(self.pending_guides.discard)
        return token

    def find(self, db, token, field):
        fp = fingerprint(token)
        return next(
            (
                x
                for x in db.all("grant").values()
                if x[field] == fp and (field != "access" or x["expires"] > now())
            ),
            None,
        )

    async def load_access_token(self, token):
        with self.store.tx() as db:
            x = self.find(db, token, "access")
            if x:
                return AccessToken(
                    token=token,
                    client_id=x["client"],
                    subject=x["member"],
                    claims={"callback_origin": x.get("callback_origin")},
                    expires_at=x["expires"],
                    scopes=["swarm"],
                    resource=self.resource,
                )

    async def load_refresh_token(self, client, refresh_token):
        with self.store.tx() as db:
            x = self.find(db, refresh_token, "refresh")
            if x and x["client"] == client.client_id:
                return RefreshToken(
                    token=refresh_token,
                    client_id=x["client"],
                    subject=x["member"],
                    scopes=["swarm"],
                )

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        with self.store.tx() as db:
            x = self.find(db, refresh_token.token, "refresh")
            if not x or x["client"] != client.client_id or scopes != ["swarm"]:
                raise TokenError(error="invalid_grant")
            return self.issue(db, client, x)

    async def revoke_token(self, token):
        with self.store.tx() as db:
            x = self.find(
                db,
                token.token,
                "refresh" if isinstance(token, RefreshToken) else "access",
            )
            if x:
                revoke(db, x["member"], x["app"])
