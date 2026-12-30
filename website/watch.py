"""Independent Swarm health checks from the website worker. No public controls."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import secrets
import tempfile
import time

import notify
from landing import valid_address


INTERVAL = 60
HOST = "mcp.longevityswarm.com"
REASONS = {
    "unavailable": "The research service didn’t respond normally. People may have trouble using the Swarm.",
    "maintenance": "The Swarm is in maintenance mode. Research access is paused.",
    "integrity": "The Swarm couldn’t verify its records, contribution receipts or daily reports.",
    "stale": "The Swarm’s internal record check stopped updating. Its last result is out of date.",
}


def fetch(path):
    with closing(http.client.HTTPSConnection(HOST, timeout=10)) as client:
        client.request("GET", path, headers={"Cache-Control": "no-cache"})
        response = client.getresponse()
        return response.status, response.read(1024)


def check(get=fetch):
    try:
        status, body = get("/health")
        if status != 200 or body != b"ready":
            return "maintenance" if body == b"maintenance" else "unavailable"
        status, body = get("/integrity")
        if status not in (200, 503):
            return "unavailable"
        result = json.loads(body)
        if result.get("checked_at"):
            stamp = datetime.fromisoformat(result["checked_at"].replace("Z", "+00:00"))
            if stamp.tzinfo is None or not -5 <= time.time() - stamp.timestamp() <= 120:
                return "stale"
        if status != 200 or result.get("ok") is not True or not result.get("checked_at"):
            return "integrity"
        return "healthy"
    except (OSError, http.client.HTTPException, AttributeError, TypeError, ValueError, OverflowError):
        return "unavailable"


def message(address, case, test):
    detected = datetime.fromtimestamp(case["since"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return {
        "from": "Longevity Swarm <hello@mail.longevityswarm.com>",
        "to": [address],
        "subject": "[Test] Longevity Swarm alert" if test else "Longevity Swarm needs attention",
        "text": ("This is a test. A simulated failure triggered this email. No action is needed."
                 if test else REASONS[case["reason"]] +
                 f"\n\nFirst detected {detected}. Two consecutive checks failed."
                 "\n\nAsk Codex to investigate the Swarm alert and verify the latest contributions."),
    }


def save(path, state):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(state, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def tick(path, result, now, *, send=notify.deliver, test=False):
    state = json.loads(path.read_text())
    state.update(checked=now, result=result)
    case = state.get("incident")
    if result == "healthy":
        if case:
            case["good"] += 1
            if case["delivery"] == "waiting" or (case["delivery"] == "sent" and case["good"] >= 2):
                del state["incident"]
    elif not case:
        state["incident"] = dict(since=now, reason=result, good=0, delivery="waiting",
                                 key="swarm-alert-" + secrets.token_hex(16))
    else:
        case["good"] = 0
        if case["delivery"] == "waiting" and now - case["since"] >= INTERVAL:
            case.update(delivery="pending", reason=result)
    # Record the incident and stable provider key before any network call.
    save(path, state)
    if case and case["delivery"] == "pending":
        send(message(state["to"], case, test), case["key"])
        case["delivery"] = "sent"
        save(path, state)
        return True
    return False


def worker(data):
    path = data / "operator-watch.json"
    while True:
        try:
            if path.is_file():
                result = check()
                if result != "healthy":
                    print("Swarm watch failed check", result)
                if tick(path, result, int(time.time())):
                    print("Swarm operator alert accepted")
        except Exception:
            # Keep checking and retry the same incident without logging personal data.
            print("Swarm watch error. Retrying.")
        time.sleep(INTERVAL)


def drill(address, send=notify.deliver):
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "test.json"
        save(path, {"to": address})
        def broken(route):
            if route == "/health":
                return 200, b"ready"
            return 503, b'{"ok":false,"checked_at":null}'
        now = int(time.time())
        sent = [tick(path, check(broken) if i < 3 else "healthy", now + INTERVAL*i,
                     send=send, test=True) for i in range(5)]
        if sent != [False, True, False, False, False] or "incident" in json.loads(path.read_text()):
            raise RuntimeError("Check alert state")
        print("Test accepted once. Duplicate suppressed. Monitor rearmed.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("enable", "preview", "test", "status"))
    args = parser.parse_args()
    path = Path(os.environ.get("LRI_DATA", "/var/data/lri")) / "operator-watch.json"
    if args.action == "enable":
        address = input("Operator email: ").strip()
        if not valid_address(address) or not os.getenv("EARLY_ACCESS_RESEND_KEY"):
            raise SystemExit("Check recipient and sender configuration")
        if path.exists():
            raise SystemExit("Already configured")
        save(path, {"to": address})
        print("Enabled")
        return
    state = json.loads(path.read_text())
    if args.action == "status":
        print(state.get("result", "waiting"), "last check", state.get("checked"),
              "delivery", state.get("incident", {}).get("delivery", "idle"))
    elif args.action == "preview":
        for test in (True, False):
            print(message(state["to"], {"since": time.time(), "reason": "integrity"}, test))
    else:
        drill(state["to"])


if __name__ == "__main__":
    main()
