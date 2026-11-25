"""Clear orphaned Qdrant points.

The vector store can outlive the database (a reset DB leaves points whose
document/preference/agent ids no longer exist). Retrieval then returns
vectors for rows that are gone or hold different content.

Usage:
  uv run python testing/e2e/clear_vectors.py            # wipe every collection
  uv run python testing/e2e/clear_vectors.py <user_id>  # only that user's points
"""

import sys

import httpx

BASE = "http://127.0.0.1:6333"
COLLECTIONS = [
    "cortex_preferences",
    "cortex_code",
    "cortex_memories",
    "cortex_conversations",
    "cortex_events",
    "cortex_docs",
]


def wipe(user_id: int | None = None) -> int:
    removed = 0
    for name in COLLECTIONS:
        while True:
            body = {"limit": 1000, "with_payload": True, "with_vector": False}
            if user_id is not None:
                body["filter"] = {"must": [{"key": "user_id", "match": {"value": user_id}}]}
            r = httpx.post(f"{BASE}/collections/{name}/points/scroll", json=body, timeout=30)
            points = r.json().get("result", {}).get("points", [])
            if not points:
                break
            ids = [p["id"] for p in points]
            httpx.post(f"{BASE}/collections/{name}/points/delete", json={"points": ids}, timeout=30)
            removed += len(ids)
            if len(ids) < 1000:
                break
    return removed


if __name__ == "__main__":
    uid = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
    n = wipe(uid)
    scope = f"user {uid}" if uid is not None else "all collections"
    print(f"removed {n} orphaned points ({scope})")
