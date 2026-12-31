"""OAuth callbacks and grant identity for the hosted Swarm."""
from ipaddress import ip_address
from urllib.parse import urlsplit

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl
from starlette.datastructures import Headers, MutableHeaders

from foundation.callbacks import app_for


def loopback(uri: AnyUrl) -> bool:
    if uri.scheme != "http" or not uri.host:
        return False
    if uri.host == "localhost":
        return True
    try:
        return ip_address(uri.host.strip("[]")).is_loopback
    except ValueError:
        return False


def valid_callback(uri: AnyUrl) -> bool:
    # MCP permits HTTPS and local HTTP callbacks. Never fetch a callback here.
    return bool(uri.host and uri.username is None and uri.password is None
                and uri.fragment is None and (uri.scheme == "https" or loopback(uri)))


class RegisteredClient(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri):
        # RFC 8252 section 7.3. A local listener can choose its port at launch.
        # The SDK still binds the token exchange to the actual authorization URI.
        if redirect_uri and valid_callback(redirect_uri) and loopback(redirect_uri):
            for registered in self.redirect_uris or ():
                if (loopback(registered) and registered.host == redirect_uri.host
                        and registered.path == redirect_uri.path and registered.query == redirect_uri.query):
                    return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def app_key(client, uri):
    # Preserve existing grant keys. Each independent registration gets its own
    # slot even when two apps use exactly the same local callback.
    return app_for(str(uri)) or "mcp-" + client.client_id


def return_address(ticket):
    if ticket["app"].startswith("mcp-"):
        uri = urlsplit(ticket["params"]["redirect_uri"])
        return f"{uri.scheme}://{uri.netloc}"
    return ""


class RegisteredOrigin:
    """Accept a client's own Origin on its authenticated MCP calls only."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] in ("/", "/mcp"):
            token = get_access_token()
            origin = (token.claims or {}).get("callback_origin") if token else None
            if origin and Headers(scope=scope).getlist("origin") == [origin]:
                # This request already passed the per-grant check. The SDK handles
                # all other origins with its fixed list. Leave browser forms alone.
                scope = dict(scope)
                del MutableHeaders(scope=scope)["origin"]
        await self.app(scope, receive, send)
