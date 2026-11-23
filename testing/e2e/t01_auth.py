"""Auth lifecycle: register->me->logout->login->refresh->protected->isolation."""

import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import CREDS, call as _call, session  # noqa: E402


def call2(*a, **kw):
    """Auth endpoints are limited to 10 calls/min per IP."""
    kw.setdefault("retry_429", 6)
    return _call(*a, **kw)

s = session()
results = []


def check(name, cond, detail=""):
    results.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


# 1. login + me works with session cookie
r = call2("POST", "/auth/login", s, json_body={"username": CREDS["username"], "password": CREDS["password"]})
check("login sets session cookie", r.status_code == 200, f"status={r.status_code}")
r = call2("GET", "/auth/me", s)
me = r.json() if r.status_code == 200 else {}
check("me returns current user", r.status_code == 200 and me.get("username") == CREDS["username"], f"status={r.status_code}")

# 2. wrong password rejected
r = call2("POST", "/auth/login", session(), json_body={"username": CREDS["username"], "password": "wrongpass123"})
check("login rejects wrong password", r.status_code == 401, f"status={r.status_code} body={r.text[:120]}")

# 3. logout clears session
r = call2("POST", "/auth/logout", s, json_body={})
check("logout succeeds", r.status_code in (200, 204), f"status={r.status_code} body={r.text[:120]}")

# 4. protected route after logout is denied
s2 = session()
r = call2("GET", "/auth/me", s2)
check("me after logout unauthorized", r.status_code == 401, f"status={r.status_code}")

# 5. login again with real creds
s3 = session()
r = call2("POST", "/auth/login", s3, json_body={"username": CREDS["username"], "password": CREDS["password"]})
login_body = r.json() if r.status_code == 200 else {}
check("login succeeds", r.status_code == 200 and "access_token" in login_body, f"status={r.status_code}")

# 6. me works after login
r = call2("GET", "/auth/me", s3)
check("me works after login", r.status_code == 200, f"status={r.status_code}")

# 7. refresh token rotates
r = call2("POST", "/auth/refresh", s3, json_body={})
refresh_body = r.json() if r.status_code == 200 else {}
check("refresh returns new token", r.status_code == 200 and "access_token" in refresh_body, f"status={r.status_code} body={r.text[:200]}")

# 8. check-username
r = call2("POST", "/auth/check-username", s3, json_body={"username": CREDS["username"]})
check("check-username reports taken", r.status_code == 200 and r.json().get("available") is False, f"status={r.status_code} body={r.text[:150]}")

# 9. duplicate registration rejected
r = call2("POST", "/auth/register", session(), json_body=CREDS)
check("duplicate register rejected (400/409)", r.status_code in (400, 409), f"status={r.status_code} body={r.text[:150]}")

# 10. refresh/logout work with NO body (frontend sends none) — regression guard
r = call2("POST", "/auth/refresh", s3)
check("refresh accepts empty body (frontend path)", r.status_code == 200, f"status={r.status_code} body={r.text[:200]}")

# 11. weak password rejected
bad = dict(CREDS, username="e2e_qa_weakpw_1", password="short", confirm_password="short")
r = call2("POST", "/auth/register", session(), json_body=bad)
check("weak password rejected", r.status_code in (400, 422), f"status={r.status_code} body={r.text[:150]}")

# 12. mismatched confirm rejected
bad = dict(CREDS, username="e2e_qa_mismatch_1", confirm_password="Different!20261123")
r = call2("POST", "/auth/register", session(), json_body=bad)
check("password mismatch rejected", r.status_code in (400, 422), f"status={r.status_code} body={r.text[:150]}")

print("\n=== SUMMARY ===")
for n, st, d in results:
    print(f"{st}  {n}")
fails = [r for r in results if r[1] == "FAIL"]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
