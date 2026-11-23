"""Raw SSE dump for the tool-approval flow."""

import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session  # noqa: E402

S = session()
call("GET", "/auth/me", S)
r = call("POST", "/conversations", S, json_body={"title": "approval raw dump"})
cid = r.json()["id"]
print("conversation:", cid)

call(
    "POST",
    f"/conversations/{cid}/messages",
    S,
    json_body={"content": "Run the shell command `echo approval-probe-ok` for me."},
)

start = time.time()
resp = S.get(
    f"http://localhost:8000/api/v1/conversations/{cid}/stream",
    stream=True,
    timeout=200,
    headers={"Accept": "text/event-stream"},
)
print("stream status:", resp.status_code)
for raw in resp.iter_lines(decode_unicode=True):
    if not raw:
        continue
    if raw.startswith("data: ") and '"type": "chunk"' in raw:
        continue  # skip token noise
    print(f"[{time.time() - start:5.1f}s] {raw[:220]}")
    if '"type": "done"' in raw:
        break
