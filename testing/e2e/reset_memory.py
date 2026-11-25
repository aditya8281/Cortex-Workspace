"""Reset a test user's memory rows and their vectors (test-data cleanup only)."""

import subprocess
import sys

USER_ID = int(sys.argv[1]) if len(sys.argv) > 1 else 14

SQL = f"""
delete from user_preferences where user_id = {USER_ID};
delete from episodic_memories where user_id = {USER_ID};
delete from long_term_memories where user_id = {USER_ID};
delete from semantic_memories where user_id = {USER_ID};
"""
out = subprocess.run(
    ["psql", "postgresql://cortex:cortex@127.0.0.1:5435/cortex", "-v", "ON_ERROR_STOP=1", "-c", SQL],
    capture_output=True,
    text=True,
)
print("db:", out.stdout.strip() or out.stderr.strip())

import httpx

for coll in ("cortex_preferences", "cortex_events", "cortex_memories"):
    try:
        flt = {"must": [{"key": "user_id", "match": {"value": USER_ID}}]}
        r = httpx.post(f"http://127.0.0.1:6333/collections/{coll}/points/scroll", timeout=10,
                       json={"filter": flt, "limit": 1000, "with_payload": True})
        pts = r.json().get("result", {}).get("points", [])
        ids = [str(p["id"]) for p in pts]
        if ids:
            httpx.post(f"http://127.0.0.1:6333/collections/{coll}/points/delete", timeout=10,
                       json={"points": ids})
        print(f"{coll}: removed {len(ids)} points")
    except Exception as e:
        print(f"{coll}: {e}")
