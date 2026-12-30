"""MCP SDK authorization callbacks for two individually approved trial connections."""

import hashlib
import re
import secrets
import time
from contextlib import nullcontext
from dataclasses import dataclass

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizeError,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthToken


def app_for(url):
    if url == "https://claude.ai/api/mcp/auth_callback":
        return "claude"
    if re.fullmatch(
        r"https://chatgpt\.com/(?:connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]+)", url
    ):
        return "chatgpt"
    return None


@dataclass
class Pair:
    who: str
    client: str
    params: object
    expires: float
    accepted: bool = False


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Pairing:
    def __init__(self, origin):
        self.origin = origin
        self.transaction = nullcontext
        self.resource = origin + "/mcp"
        self.clients, self.requests, self.codes, self.tokens = {}, {}, {}, {}

    def expire(self):
        now = time.time()
        for store in (self.requests, self.codes, self.tokens):
            for k, obj in list(store.items()):
                if (obj.expires if isinstance(obj, Pair) else obj.expires_at) <= now:
                    del store[k]

    async def register_client(self, client_info):
        with self.transaction():
            self.register(client_info)

    def register(self, client_info):
        redirects = {app_for(str(u)) for u in client_info.redirect_uris}
        if (
            None in redirects
            or len(redirects) != 1
            or len(self.clients) >= 100
            or len(client_info.model_dump_json()) > 8192
        ):
            raise RegistrationError(
                error="invalid_client_metadata", error_description="Trial callback unavailable"
            )
        self.clients[client_info.client_id] = client_info

    async def get_client(self, client_id):
        with self.transaction(False):
            return self.clients.get(client_id)

    async def authorize(self, client, params):
        self.expire()
        who = app_for(str(params.redirect_uri))
        if (
            not who
            or params.resource not in (None, self.resource)
            or len(self.requests) >= 40
            or set(params.scopes or []) - {"trial"}
        ):
            raise AuthorizeError(
                error="invalid_request", error_description="Wrong resource or unavailable"
            )
        ticket = secrets.token_hex(16)
        self.requests[ticket] = Pair(who, client.client_id, params, time.time() + 600)
        return self.origin + "/pair/" + ticket

    def approve_pair(self, ticket, who):
        self.expire()
        item = self.requests.get(ticket)
        if not item or item.who != who or item.accepted:
            raise ValueError("Pairing unavailable")
        item.accepted = True

    def finish(self, ticket):
        self.expire()
        pair = self.requests.get(ticket)
        if not pair or not pair.accepted:
            raise ValueError("Pairing not approved")
        del self.requests[ticket]
        code = secrets.token_urlsafe(32)
        p = pair.params
        self.codes[code] = AuthorizationCode(
            code=code,
            client_id=pair.client,
            code_challenge=p.code_challenge,
            redirect_uri=p.redirect_uri,
            redirect_uri_provided_explicitly=p.redirect_uri_provided_explicitly,
            expires_at=time.time() + 90,
            scopes=["trial"],
            resource=self.resource,
            subject=pair.who,
        )
        return construct_redirect_uri(str(p.redirect_uri), code=code, state=p.state)

    async def load_authorization_code(self, client, authorization_code):
        self.expire()
        item = self.codes.get(authorization_code)
        return item if item and item.client_id == client.client_id else None

    async def exchange_authorization_code(self, client, authorization_code):
        with self.transaction():
            return self.issue(client, authorization_code)

    def issue(self, client, authorization_code):
        self.expire()
        if (
            authorization_code.client_id != client.client_id
            or self.codes.pop(authorization_code.code, None) != authorization_code
        ):
            raise TokenError(error="invalid_grant")
        self.disconnect(authorization_code.subject)
        token = secrets.token_urlsafe(32)
        self.tokens[fingerprint(token)] = AccessToken(
            token="",
            client_id=client.client_id,
            scopes=["trial"],
            subject=authorization_code.subject,
            resource=self.resource,
            expires_at=int(time.time()) + 14400,
        )
        return OAuthToken(access_token=token, token_type="Bearer", expires_in=14400, scope="trial")

    def disconnect(self, who):
        for store in (self.requests, self.codes, self.tokens):
            for k, obj in list(store.items()):
                if (obj.who if isinstance(obj, Pair) else obj.subject) == who:
                    del store[k]

    async def load_access_token(self, token: str):
        with self.transaction(False):
            self.expire()
            grant = self.tokens.get(fingerprint(token))
            return grant.model_copy(update={"token": token}) if grant else None

    async def revoke_token(self, token):
        with self.transaction():
            self.tokens.pop(fingerprint(token.token), None)

    async def load_refresh_token(self, client, refresh_token):
        return None

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        raise TokenError(error="invalid_grant")
