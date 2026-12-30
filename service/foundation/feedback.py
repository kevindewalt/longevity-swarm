"""Private product feedback. No public record, identity field or research receipt."""
import secrets

from foundation.auth import now
from swarm.commons import require


def receive(db, app, message):
    require(message.strip(), "What feedback would you like to send?")
    ident = secrets.token_hex(16)
    db.put("feedback", ident, dict(message=message, app=app, at=now()))
    return dict(received=True, feedback_id=ident, visibility="Private to the Swarm team")
