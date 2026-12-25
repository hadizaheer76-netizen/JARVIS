import os
import time
import uuid
from collections import deque
from contextlib import contextmanager

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from flask import Flask, jsonify, redirect, request, send_from_directory, session
from psycopg.types.json import Jsonb

BASE = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ["SECRET_KEY"],
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Strict",
    PERMANENT_SESSION_LIFETIME=8 * 60 * 60,
    MAX_CONTENT_LENGTH=32 * 1024,
)

# ---------------------------------------------------------------- secrets
# Everything secret comes from the host's environment settings, never from code.
hasher = PasswordHasher()
ADMIN_HASH = hasher.hash(os.environ["ADMIN_PASSWORD"])
DATABASE_URL = os.environ["DATABASE_URL"]

_raw_key = os.environ["ENCRYPTION_KEY"].encode()
if len(_raw_key) < 32:
    raise RuntimeError("ENCRYPTION_KEY must be at least 32 characters long.")
# Derive a proper 256-bit key from the long secret, then use AES-256-GCM.
_aes = AESGCM(
    HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"cyprus-data-key-v1").derive(_raw_key)
)


def seal(text, purpose):
    """Encrypt text. 'purpose' is bound to the ciphertext so it can't be swapped between rows."""
    nonce = os.urandom(12)
    return _aes.encrypt(nonce, text.encode("utf-8"), purpose.encode()), nonce


def unseal(ciphertext, nonce, purpose):
    return _aes.decrypt(bytes(nonce), bytes(ciphertext), purpose.encode()).decode("utf-8")


# --------------------------------------------------------------- database
@contextmanager
def db():
    with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
        yield conn


def audit(actor, action, detail=None, outcome="ok"):
    """Append a line to the tamper-proof audit log. Never breaks the request if it fails."""
    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO audit_log (actor, action, detail, outcome) VALUES (%s, %s, %s, %s)",
                (actor, action, Jsonb(detail or {}), outcome),
            )
    except Exception:
        app.logger.exception("audit write failed")


def valid_uuid(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------- brute-force protection
WINDOW = 15 * 60
fails_by_ip = {}
fails_all = deque()


def client_ip():
    forwarded = request.headers.get("X-Forwarded-For", request.remote_addr or "")
    return forwarded.split(",")[-1].strip()


def prune(q):
    cutoff = time.time() - WINDOW
    while q and q[0] < cutoff:
        q.popleft()


def locked_out(ip):
    prune(fails_all)
    q = fails_by_ip.setdefault(ip, deque())
    prune(q)
    return len(q) >= 5 or len(fails_all) >= 20


def record_fail(ip):
    now = time.time()
    fails_by_ip.setdefault(ip, deque()).append(now)
    fails_all.append(now)


def logged_in():
    return session.get("auth") is True


# ---------------------------------------------------------------- headers
@app.after_request
def secure(resp):
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    )
    resp.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "camera=(), geolocation=()"
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------ pages
@app.get("/app.css")
def css():
    return send_from_directory(BASE, "app.css")


@app.get("/chat.js")
def js():
    return send_from_directory(BASE, "chat.js")


@app.get("/")
def home():
    if not logged_in():
        return redirect("/login")
    return send_from_directory(BASE, "chat.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    with open(os.path.join(BASE, "login.html"), encoding="utf-8") as f:
        page = f.read()
    ip = client_ip()
    if request.method == "POST":
        if locked_out(ip):
            audit("unknown", "login", {"ip": ip}, "locked_out")
            return page.replace("{{msg}}", "Too many attempts. Wait 15 minutes."), 429
        password = request.form.get("password", "")[:200]
        try:
            hasher.verify(ADMIN_HASH, password)
        except VerifyMismatchError:
            record_fail(ip)
            audit("unknown", "login", {"ip": ip}, "wrong_password")
            return page.replace("{{msg}}", "Wrong password."), 401
        session.clear()
        session["auth"] = True
        session.permanent = True
        audit("admin", "login", {"ip": ip}, "ok")
        return redirect("/")
    return page.replace("{{msg}}", "")


@app.post("/logout")
def logout():
    if logged_in():
        audit("admin", "logout", {"ip": client_ip()}, "ok")
    session.clear()
    return redirect("/login")


# ------------------------------------------------------------------- chat
@app.post("/api/chat")
def chat():
    if not logged_in():
        return jsonify(error="Not signed in."), 401
    data = request.get_json(silent=True) or {}
    text = str(data.get("message", "")).strip()[:4000]
    if not text:
        return jsonify(error="Empty message."), 400
    cid = None
    if data.get("conversation_id"):
        cid = valid_uuid(data["conversation_id"])
        if cid is None:
            return jsonify(error="Bad conversation."), 400

    # Stage 3 connects the Claude API here.
    reply = "Cyprus is online, but the brain is not connected yet. I received: " + text

    try:
        with db() as conn:
            if cid is None:
                title_ct, title_nonce = seal(text[:60], "title")
                cid = str(
                    conn.execute(
                        "INSERT INTO conversations (title_enc, title_nonce) VALUES (%s, %s) RETURNING id",
                        (title_ct, title_nonce),
                    ).fetchone()[0]
                )
            elif not conn.execute("SELECT 1 FROM conversations WHERE id = %s", (cid,)).fetchone():
                return jsonify(error="Conversation not found."), 404
            for role, content in (("user", text), ("assistant", reply)):
                ct, nonce = seal(content, "message:" + cid)
                conn.execute(
                    "INSERT INTO messages (conversation_id, role, content_enc, nonce) VALUES (%s, %s, %s, %s)",
                    (cid, role, ct, nonce),
                )
            conn.execute("UPDATE conversations SET updated_at = now() WHERE id = %s", (cid,))
    except Exception:
        app.logger.exception("saving chat failed")
        return jsonify(error="Memory is unavailable right now. Try again in a moment."), 503

    audit("admin", "chat", {"conversation": cid}, "ok")
    return jsonify(reply=reply, conversation_id=cid)


@app.get("/api/history")
def history():
    if not logged_in():
        return jsonify(error="Not signed in."), 401
    cid = request.args.get("id")
    if cid:
        cid = valid_uuid(cid)
        if cid is None:
            return jsonify(error="Bad conversation."), 400
    try:
        with db() as conn:
            if cid is None:
                row = conn.execute("SELECT id FROM conversations ORDER BY updated_at DESC LIMIT 1").fetchone()
                if not row:
                    return jsonify(conversation_id=None, messages=[])
                cid = str(row[0])
            rows = conn.execute(
                "SELECT role, content_enc, nonce FROM messages WHERE conversation_id = %s ORDER BY id ASC LIMIT 200",
                (cid,),
            ).fetchall()
        messages = [{"role": r, "content": unseal(c, n, "message:" + cid)} for r, c, n in rows]
    except Exception:
        app.logger.exception("loading history failed")
        return jsonify(error="Memory is unavailable right now."), 503
    return jsonify(conversation_id=cid, messages=messages)


@app.get("/api/conversations")
def conversations():
    if not logged_in():
        return jsonify(error="Not signed in."), 401
    try:
        with db() as conn:
            rows = conn.execute(
                "SELECT id, title_enc, title_nonce, updated_at FROM conversations ORDER BY updated_at DESC LIMIT 30"
            ).fetchall()
        items = [
            {"id": str(i), "title": unseal(t, n, "title") if t else "Untitled", "updated_at": u.isoformat()}
            for i, t, n, u in rows
        ]
    except Exception:
        app.logger.exception("listing conversations failed")
        return jsonify(error="Memory is unavailable right now."), 503
    return jsonify(conversations=items)
