"""Mint one single-use ProjectFlow DEV sign-in link (existing magic-link
mechanism: login_tokens, 15 min TTL, confirm-click + CSRF on /auth/verify)
and write it ONLY to a new 0600 file. Never printed. Creates the DEV admin
user on first use (so no bootstrap token is ever logged).

usage: python pf_login_link.py --db <pf dev db> --email <label> --base-url <url> --out <0600 file>
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
from datetime import timedelta
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--email", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    from app.db import Database
    from app.services import auth_service as auth
    db = Database(a.db)
    db.init()
    svc = auth.AuthService(db, email_sender=None)
    user = svc.get_or_create_user(a.email.strip().lower())
    raw = secrets.token_urlsafe(32)
    expires = auth._now() + timedelta(minutes=auth.LOGIN_TOKEN_TTL_MINUTES)
    db.execute("INSERT INTO login_tokens(user_id,email,token_hash,expires_at) VALUES(?,?,?,?)",
               (user["id"], user["email"], auth._hash_token(raw), auth._iso(expires)))
    db.event("user", user["id"], "LOGIN_LINK_MINTED_DEV_CLI", "written to 0600 file")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.out.exists():
        a.out.unlink()
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(f"{a.base_url.rstrip('/')}/auth/verify?token={raw}\n")
    print(f"LOGIN_LINK_WRITTEN {a.out} (single use, {auth.LOGIN_TOKEN_TTL_MINUTES} min; secret not printed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
