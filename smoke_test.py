"""End-to-end smoke test for the running Multi-Tenant RAG server.

Usage (server must already be running, Docker containers up):
    python smoke_test.py                     # default http://127.0.0.1:8001
    python smoke_test.py http://127.0.0.1:8000

Uses only the Python standard library, so no extra install is needed.
It creates two throw-away organizations (SmokeOrg-A / SmokeOrg-B) with random emails.
Run it at most once per minute: it deliberately uses up user A's rate limit.
"""
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001").rstrip("/")
TIMEOUT = 180  # first upload/ask loads the embedding model, which can be slow
results = []


def call(method, path, *, json_body=None, form=None, headers=None, raw=None, ctype=None):
    """Returns (status_code, response_headers, parsed_body)."""
    headers = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif raw is not None:
        data = raw
        headers["Content-Type"] = ctype
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body, status, hdrs = resp.read(), resp.status, resp.headers
    except urllib.error.HTTPError as e:
        body, status, hdrs = e.read(), e.code, e.headers
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
        # Server down, wrong port, or request timed out: report it instead of crashing.
        return 0, {}, f"connection problem: {e}"
    try:
        parsed = json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        parsed = body.decode("utf-8", errors="replace")[:300]
    return status, hdrs, parsed


def multipart(filename, content):
    boundary = "----smoke" + uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return head + content + tail, f"multipart/form-data; boundary={boundary}"


def check(name, ok, detail=""):
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {detail}" if detail and not ok else ""))
    return ok


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def signup_and_login(tag):
    email = f"smoke_{tag}_{uuid.uuid4().hex[:8]}@smoketest.dev"
    password = "SmokePass#12345"
    s, _, body = call("POST", "/auth/signup",
                      json_body={"org_name": f"SmokeOrg-{tag}", "email": email, "password": password})
    check(f"signup org {tag} returns 201", s == 201, f"{s} {body}")
    s, _, body = call("POST", "/auth/login", form={"username": email, "password": password})
    ok = check(f"login org {tag} returns token", s == 200 and isinstance(body, dict) and "access_token" in body,
               f"{s} {body}")
    return email, password, (body["access_token"] if ok else None)


def main():
    print(f"Testing server at {BASE}\n")

    s, _, body = call("GET", "/health")
    if not check("GET /health returns 200", s == 200, f"{s} {body}"):
        print("\nServer not reachable or unhealthy. Check that uvicorn/fastapi is running and the port is right.")
        return

    email_a, pass_a, token_a = signup_and_login("A")
    email_b, pass_b, token_b = signup_and_login("B")
    if not token_a or not token_b:
        print("\nCannot continue without tokens.")
        return

    s, _, _ = call("POST", "/auth/login", form={"username": email_a, "password": "wrong-password"})
    check("wrong password returns 401", s == 401, str(s))

    s, _, body = call("GET", "/auth/me", headers=auth(token_a))
    check("GET /auth/me returns admin user", s == 200 and isinstance(body, dict) and body.get("role") == "admin",
          f"{s} {body}")

    s, _, _ = call("POST", "/chat/ask", json_body={"question": "hello there"})
    check("ask without token returns 401", s == 401, str(s))

    # ---------- uploads ----------
    text = b"Zorbex Company leave policy: every employee receives 17 days of paid leave each year."
    data, ctype = multipart("policy.txt", text)
    s, _, body = call("POST", "/documents/upload", headers=auth(token_a), raw=data, ctype=ctype)
    ok = check("upload .txt returns 201 + completed",
               s == 201 and isinstance(body, dict) and body.get("status") == "completed"
               and body.get("chunks_created", 0) >= 1, f"{s} {body}")

    data, ctype = multipart("fake.pdf", b"this is not really a pdf")
    s, _, body = call("POST", "/documents/upload", headers=auth(token_a), raw=data, ctype=ctype)
    check("corrupt .pdf returns 400 (not 500)", s == 400, f"{s} {body}")

    data, ctype = multipart("huge.txt", b"a" * (10 * 1024 * 1024 + 1))
    s, _, body = call("POST", "/documents/upload", headers=auth(token_a), raw=data, ctype=ctype)
    check("file over 10 MB returns 413", s == 413, f"{s} {body}")

    data, ctype = multipart("notes.docx", b"x")
    s, _, body = call("POST", "/documents/upload", headers=auth(token_a), raw=data, ctype=ctype)
    check("unsupported extension returns 400", s == 400, f"{s} {body}")

    # ---------- ask + cache ----------
    q = "How many days of paid leave does each employee get?"
    s, _, body = call("POST", "/chat/ask", headers=auth(token_a), json_body={"question": q})
    good = s == 200 and isinstance(body, dict)
    check("ask returns 200 with sources", good and len(body.get("sources", [])) >= 1, f"{s} {body}")
    if good:
        check("answer mentions 17 days", "17" in body.get("answer", ""), body.get("answer", "")[:200])
        check("first ask is not cached", body.get("cached") is False, str(body.get("cached")))
        print(f"       answer: {body.get('answer', '')[:160]!r}")
        print(f"       latency_ms (uncached): {body.get('latency_ms')}")
        if body.get("answer", "").startswith("[Fallback Mode"):
            print("       NOTE: Fallback Mode is active (Gemini key missing/failed). Check server log for the real error.")

    s, _, body = call("POST", "/chat/ask", headers=auth(token_a), json_body={"question": q})
    if s == 200 and isinstance(body, dict):
        answer = body.get("answer", "")
        if answer.startswith("[Fallback Mode"):
            print("[SKIP] cache check: fallback answers are intentionally not cached")
        else:
            check("same question again is cached", body.get("cached") is True, str(body.get("cached")))
            print(f"       latency_ms (cached): {body.get('latency_ms')}")
    else:
        check("second ask returns 200", False, f"{s} {body}")

    # ---------- tenant isolation ----------
    s, _, body = call("POST", "/chat/ask", headers=auth(token_b), json_body={"question": q})
    if s == 200 and isinstance(body, dict):
        leaked = ("17" in body.get("answer", "")) or any(
            "policy.txt" in src.get("filename", "") for src in body.get("sources", []))
        check("TENANT ISOLATION: org B cannot see org A's document", not leaked,
              f"answer={body.get('answer', '')[:150]!r} sources={body.get('sources')}")
    else:
        check("org B ask returns 200", False, f"{s} {body}")

    s, _, body = call("GET", "/documents/", headers=auth(token_b))
    if s == 200 and isinstance(body, list):
        check("org B document list is empty", len(body) == 0, f"{len(body)} docs visible")

    # ---------- rate limit ----------
    # User A has made 2 successful asks so far. The 11th request inside 60 s must be rejected.
    statuses = []
    retry_after = None
    for i in range(12):
        s, hdrs, _ = call("POST", "/chat/ask", headers=auth(token_a), json_body={"question": q})
        statuses.append(s)
        if s == 429:
            retry_after = hdrs.get("Retry-After")
            break
    total_before_block = 2 + statuses.count(200)
    check("rate limit: 429 appears after 10 allowed requests",
          429 in statuses and total_before_block == 10, f"allowed={total_before_block}, statuses={statuses}")
    check("rate limit: Retry-After header present", retry_after is not None, str(retry_after))

    print(f"\n{sum(results)}/{len(results)} checks passed.")
    if not all(results):
        print("Copy the FAIL lines above (and the last 30 lines of the server terminal) back to Claude.")
    print("Manual checks still to do: (1) set GEMINI_API_KEY empty and confirm the answer starts with "
          "'[Fallback Mode - LLM unavailable]' with no exception text; (2) open the frontend at "
          f"{BASE}/ and try login + ask there.")


if __name__ == "__main__":
    main()
