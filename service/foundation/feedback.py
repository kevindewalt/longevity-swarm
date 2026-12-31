"""Private product feedback. Only the authenticated account supplies the sender."""
import secrets

from foundation.auth import now
from swarm.commons import require


def receive(db, person, message):
    require(message.strip(), "What feedback would you like to send?")
    ident = secrets.token_hex(16)
    db.put("feedback", ident, dict(message=message, app=person["app"], at=now(),
                                   swarm_name=person["member"]))
    return dict(received=True, feedback_id=ident, visibility="Private to the Swarm team")
