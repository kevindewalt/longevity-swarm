"""Recognize established callback URLs and index opaque credentials."""
import hashlib
import re


def app_for(url):
    if url == "https://claude.ai/api/mcp/auth_callback":
        return "claude"
    if re.fullmatch(
        r"https://chatgpt\.com/(?:connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]+)", url
    ):
        return "chatgpt"
    return None


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()
