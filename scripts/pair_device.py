#!/usr/bin/env python3
"""Pair a board by claiming its enrollment code as a given user.

Usage: pair_device.py <email> <code> [label] [base-url]

Logs in through the normal web form (same path a browser takes), reads the
CSRF token off /enroll, then posts the code. Prints the resulting device page.
The password is read from $PERRON_PW so it never lands in argv/history.
"""
import os
import re
import sys

import requests

email = sys.argv[1]
code = sys.argv[2].strip().upper()
label = sys.argv[3] if len(sys.argv) > 3 else "CrowPanel 5.79"
base = sys.argv[4] if len(sys.argv) > 4 else "https://board.example.org"
pw = os.environ["PERRON_PW"]

s = requests.Session()
s.headers["User-Agent"] = "perron-pair/1.0"

r = s.post(f"{base}/login", data={"email": email, "password": pw, "next": "/"}, timeout=20)
print("login:", r.status_code, r.url)
if "/login" in r.url:
    sys.exit("login failed (check the password)")

r = s.get(f"{base}/enroll", timeout=20)
print("enroll page:", r.status_code)
m = re.search(r'name="csrf-token"\s+content="([^"]+)"', r.text) or re.search(
    r'name="csrf_token"\s+value="([^"]+)"', r.text
)
if not m:
    print(r.text[:400])
    sys.exit("no csrf token found")
csrf = m.group(1)

r = s.post(
    f"{base}/enroll",
    data={"code": code, "label": label, "csrf_token": csrf},
    timeout=30,
    allow_redirects=True,
)
print("claim:", r.status_code, r.url)
body = re.sub(r"<[^>]+>", " ", r.text)
body = re.sub(r"\s+", " ", body)
print(body[:600])
