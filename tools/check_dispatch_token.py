"""Checks the GitHub dispatch token in .env WITHOUT printing it.

Confirms it can see the workflow (Actions access) and CANNOT write repo code.
Run: python tools/check_dispatch_token.py
"""
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"
REPO = "brookkie/hcc-tracker"


def call(token, method, path, body=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "hcc-token-check",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def main():
    lines = ENV.read_text(encoding="utf-8").splitlines()
    labelled = [l for l in lines if l.startswith("GH_DISPATCH_TOKEN=")]
    bare = [l for l in lines if re.match(r"\s*(github_pat_|ghp_)", l)]
    if bare:
        print("A token line is missing its 'GH_DISPATCH_TOKEN=' label; fix .env first.")
        return 1
    if len(labelled) != 1:
        print(f"Expected exactly one GH_DISPATCH_TOKEN line, found {len(labelled)}.")
        return 1
    token = "".join(ch for ch in labelled[0].split("=", 1)[1] if 33 <= ord(ch) <= 126)
    print("Looks like a fine-grained token:", token.startswith("github_pat_"))
    s = call(token, "GET", "/actions/workflows/tracker.yml")
    print("Can see the tracker workflow:", s == 200, f"(HTTP {s})")
    s2 = call(token, "PUT", "/contents/token-scope-test.txt", {"message": "scope test", "content": "eA=="})
    print("Blocked from writing code:", s2 in (403, 404), f"(HTTP {s2})")
    return 0 if s == 200 and s2 in (403, 404) else 1


if __name__ == "__main__":
    sys.exit(main())
