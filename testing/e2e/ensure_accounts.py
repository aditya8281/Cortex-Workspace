"""Make sure the E2E test accounts exist (self-heals after a database reset)."""

import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import CREDS, call, session  # noqa: E402

ACCOUNTS = [
    dict(CREDS),
    dict(
        CREDS,
        username="e2e_qa_iso_b",
        full_name="Isolation User B",
        nickname="IsoB",
    ),
]


def ensure(username: str, payload: dict) -> None:
    r = call("POST", "/auth/check-username", session(), json_body={"username": username})
    if r.status_code == 200 and r.json().get("available") is False:
        print(f"{username}: already registered")
        return
    r = call("POST", "/auth/register", session(), json_body=payload)
    if r.status_code in (200, 201):
        print(f"{username}: registered (id={r.json().get('user', {}).get('id')})")
    elif "already registered" in r.text.lower():
        print(f"{username}: already registered")
    else:
        print(f"{username}: FAILED {r.status_code} {r.text[:200]}")


for account in ACCOUNTS:
    ensure(account["username"], account)
