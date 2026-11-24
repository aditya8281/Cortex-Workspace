"""Agent run → notification → feedback loop.

Creates an agent, runs it, waits for completion, then checks that the run
produced a notification and that metrics/feedback endpoints see it.
"""

import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")

from client import call, session_for  # noqa: E402

USER = "e2e_qa_20261123"
PASS = "QaTest!20261123x"


def main():
    s = session_for(USER, PASS)

    agents = call("GET", "/agents", s=s)
    print("agents:", agents.status_code, agents.text[:120])

    # Reuse an existing agent if there is one, otherwise create one.
    agent_id = None
    try:
        for a in agents.json().get("agents", []):
            agent_id = a["id"]
            break
    except Exception:
        pass

    if agent_id is None:
        created = call(
            "POST",
            "/agents",
            s=s,
            json_body={
                "name": "e2e gap probe",
                "description": "verifies the run → notification → feedback loop",
                "system_prompt": "Reply with the single word: acknowledged.",
                "model_id": "local",
            },
        )
        print("create agent:", created.status_code, created.text[:160])
        agent_id = created.json()["id"]

    run = call(
        "POST",
        "/agents/runs",
        s=s,
        json_body={"agent_id": agent_id, "input": "say acknowledged"},
        timeout=120,
    )
    print("start run:", run.status_code, run.text[:200])
    run_id = run.json().get("run_id")

    # Poll for completion.
    status = None
    for _ in range(40):
        time.sleep(5)
        r = call("GET", f"/agents/runs/{run_id}", s=s)
        if r.status_code != 200:
            print("run poll failed:", r.status_code, r.text[:120])
            break
        status = r.json().get("run", {}).get("status")
        if status in ("completed", "failed"):
            break
    print("run status:", status)

    notes = call("GET", "/notifications?limit=10", s=s)
    print("notifications:", notes.status_code, notes.text[:300])

    metrics = call("GET", "/agents/metrics", s=s)
    print("metrics:", metrics.status_code, metrics.text[:200])

    feedback = call(
        "POST",
        f"/agents/runs/{run_id}/feedback",
        s=s,
        json_body={"rating": 4, "comment": "gap probe feedback"},
    )
    print("feedback:", feedback.status_code, feedback.text[:200])

    listed = call("GET", f"/agents/runs/{run_id}/feedback", s=s)
    print("feedback list:", listed.status_code, listed.text[:200])

    if notes.status_code == 200:
        items = notes.json().get("notifications", [])
        if items:
            nid = items[0]["id"]
            before = call("GET", "/notifications?limit=10", s=s).json().get("total")
            deleted = call("DELETE", f"/notifications/{nid}", s=s)
            after = call("GET", "/notifications?limit=10", s=s).json().get("total")
            print(
                f"dismiss: {deleted.status_code} total {before} -> {after}",
                deleted.text[:120],
            )


if __name__ == "__main__":
    main()
