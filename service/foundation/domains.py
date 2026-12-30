"""Stable collection identity and the external URL for participants."""

COLLECTION = "https://lri-swarm-beta-v1.onrender.com"
PUBLIC = "https://mcp.longevityswarm.com"


def public_origin(origin):
    return PUBLIC if origin == COLLECTION else origin


def endpoint(origin):
    return origin if origin == PUBLIC else origin + "/mcp"
