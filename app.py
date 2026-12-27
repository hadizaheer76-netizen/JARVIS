import json
import os
import re
import time
import uuid
from collections import deque
from contextlib import contextmanager

import psycopg
import requests
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from flask import Flask, Response, jsonify, redirect, request, send_from_directory, session, stream_with_context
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
        "default-src 'self'; script-src 'self' https://cdnjs.cloudflare.com; style-src 'self'; "
        "img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    )
    resp.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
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


# ------------------------------------------------------------------ brain
# BRAIN_PROVIDER = "gemini" (free, not private) or "claude" (paid, private by default).
PROVIDER = os.environ.get("BRAIN_PROVIDER", "gemini").lower()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")
SYSTEM = (
    "You are Cyprus, a private personal AI assistant for its owner. "
    "Be clear, direct and concise, and keep answers short unless asked for detail. "
    "If you are unsure, say so instead of guessing."
)


class BrainError(Exception):
    pass


def _fail(r):
    try:
        err = r.json().get("error", {})
        msg = err.get("message") if isinstance(err, dict) else str(err)
    except Exception:
        msg = r.text[:120]
    raise BrainError(f"{PROVIDER} error {r.status_code}: {(msg or '')[:200]}")


def _sse(r):
    r.encoding = "utf-8"
    for line in r.iter_lines(decode_unicode=True):
        if line and line.startswith("data:"):
            try:
                yield json.loads(line[5:])
            except ValueError:
                continue


_mcache = {"t": 0.0, "names": []}


PREFERRED_MODELS = [
    "gemini-2.5-flash-lite", "gemini-2.0-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash",
]
_bad = {}  # model name -> time until we skip it (404, quota, overloaded, or hanging)


def saved_model():
    try:
        with db() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'gemini_model'").fetchone()
        return row[0] if row and isinstance(row[0], str) else None
    except Exception:
        return None


def save_model(name):
    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('gemini_model', %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (Jsonb(name),),
            )
    except Exception:
        app.logger.warning("could not save the working model")


def gemini_models():
    """Order: your pinned model, the last one that worked, fast stable ones, then whatever Google lists."""
    if _mcache["names"] and time.time() - _mcache["t"] < 3600:
        return _mcache["names"]
    found, fresh = [], time.time()
    try:
        r = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            timeout=10,
        )
        r.raise_for_status()
        skip = ("tts", "image", "live", "embedding", "robotics", "computer", "audio", "vision",
                "learnlm", "aqa", "exp", "preview", "latest", "thinking", "gemma")
        for m in r.json().get("models", []):
            n = m.get("name", "").split("/")[-1]
            if n.startswith("gemini") and "generateContent" in m.get("supportedGenerationMethods", []) \
                    and not any(x in n for x in skip):
                found.append(n)
    except Exception:
        app.logger.warning("listing gemini models failed")
        fresh = time.time() - 3300  # retry sooner

    def rank(n):
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        return (0 if "lite" in n else 1, -(float(v.group(1)) if v else 0.0))

    found.sort(key=rank)
    pinned = os.environ.get("GEMINI_MODEL")
    ordered = []
    for n in ([pinned] if pinned else []) + [saved_model()] + PREFERRED_MODELS + found + ["gemini-flash-latest"]:
        if n and n not in ordered:
            ordered.append(n)
    app.logger.info("gemini candidates: %s", ", ".join(ordered[:12]))
    _mcache.update(t=fresh, names=ordered)
    return ordered


def gemini_stream(history):
    """Try models in turn, skip dead ones quickly, remember what works, and never wait more than ~35s."""
    notes, tried = [], []
    deadline = time.time() + 35
    queue = list(gemini_models()[:14])
    while queue and len(tried) < 12 and time.time() < deadline:
        name = queue.pop(0)
        if name in tried or _bad.get(name, 0) > time.time():
            continue
        tried.append(name)
        started = False
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{name}:streamGenerateContent?alt=sse",
                headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                json={
                    "systemInstruction": {"parts": [{"text": SYSTEM}]},
                    "contents": [
                        {"role": "user" if ro == "user" else "model", "parts": [{"text": t}]} for ro, t in history
                    ],
                    "generationConfig": {"maxOutputTokens": 1024},
                },
                stream=True,
                timeout=(5, 10),
            )
            if r.status_code in (403, 404, 429, 500, 502, 503, 504):
                app.logger.warning("gemini %s -> %s %s", name, r.status_code, r.text[:160].replace("\n", " "))
                notes.append(f"{name}:{r.status_code}")
                _bad[name] = time.time() + (3600 if r.status_code in (403, 404) else 300)
                hint = re.search(r"use models/([\w.\-]+)", r.text) if r.status_code == 404 else None
                if hint and hint.group(1) not in tried:
                    queue.insert(0, hint.group(1))
                continue
            if r.status_code != 200:
                _fail(r)
            for ev in _sse(r):
                for cand in ev.get("candidates", []):
                    for p in (cand.get("content") or {}).get("parts", []):
                        if p.get("text") and not p.get("thought"):
                            if not started:
                                was_first = _mcache["names"][:1] == [name]
                                _mcache["names"] = [name] + [n for n in _mcache["names"] if n != name]
                                if not was_first:
                                    save_model(name)
                            started = True
                            yield p["text"]
            if started:
                return
            notes.append(f"{name}:empty")
        except (requests.Timeout, requests.ConnectionError) as exc:
            if started:
                raise
            app.logger.warning("gemini %s slow or unreachable: %s", name, type(exc).__name__)
            notes.append(f"{name}:timeout")
            _bad[name] = time.time() + 300
    raise BrainError("No Gemini model answered in time (" + ", ".join(notes) + ")")


def think_stream(history):
    """Yield the reply in small pieces as the model writes it."""
    if PROVIDER == "claude":
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"],
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": CLAUDE_MODEL,
                "max_tokens": 1024,
                "stream": True,
                "system": SYSTEM,
                "messages": [{"role": ro, "content": t} for ro, t in history],
            },
            stream=True,
            timeout=(5, 60),
        )
        if r.status_code != 200:
            _fail(r)
        for ev in _sse(r):
            d = ev.get("delta") or {}
            if ev.get("type") == "content_block_delta" and d.get("type") == "text_delta":
                yield d.get("text", "")
        return
    yield from gemini_stream(history)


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

    history = []
    if cid:
        try:
            with db() as conn:
                rows = conn.execute(
                    "SELECT role, content_enc, nonce FROM messages WHERE conversation_id = %s "
                    "ORDER BY id DESC LIMIT 12",
                    (cid,),
                ).fetchall()
            history = [(r, unseal(c, n, "message:" + cid)) for r, c, n in reversed(rows)]
        except Exception:
            app.logger.exception("loading context failed")
    history.append(("user", text))

    def line(obj):
        return json.dumps(obj) + "\n"

    def run():
        nonlocal cid
        reply = ""
        try:
            for piece in think_stream(history):
                reply += piece
                yield line({"t": piece})
        except Exception as exc:
            name = type(exc).__name__
            if isinstance(exc, BrainError):
                msg = str(exc)
            elif "Timeout" in name:
                msg = "The brain took too long to answer. Try again."
            else:
                msg = "The brain could not answer. Check the API key and model name in Render."
            app.logger.warning("brain failed: %s", name)
            audit("admin", "brain", {"provider": PROVIDER, "error": name}, "error")
            yield line({"error": msg})
            return
        reply = reply.strip() or "I have no answer for that."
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
                    yield line({"error": "That chat was deleted. Start a new chat."})
                    return
                for role, content in (("user", text), ("assistant", reply)):
                    ct, nonce = seal(content, "message:" + cid)
                    conn.execute(
                        "INSERT INTO messages (conversation_id, role, content_enc, nonce) VALUES (%s, %s, %s, %s)",
                        (cid, role, ct, nonce),
                    )
                conn.execute("UPDATE conversations SET updated_at = now() WHERE id = %s", (cid,))
        except Exception:
            app.logger.exception("saving chat failed")
            yield line({"error": "Reply shown, but memory is unavailable so it was not saved."})
            return
        audit("admin", "chat", {"conversation": cid}, "ok")
        yield line({"done": True, "conversation_id": cid, "reply": reply})

    return Response(
        stream_with_context(run()),
        mimetype="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )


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


@app.get("/api/status")
def status():
    if not logged_in():
        return jsonify(error="Not signed in."), 401
    return jsonify(provider=PROVIDER, private_safe=PROVIDER == "claude")


@app.delete("/api/conversations/<cid>")
def delete_conversation(cid):
    if not logged_in():
        return jsonify(error="Not signed in."), 401
    cid = valid_uuid(cid)
    if cid is None:
        return jsonify(error="Bad conversation."), 400
    try:
        with db() as conn:
            conn.execute("DELETE FROM conversations WHERE id = %s", (cid,))
    except Exception:
        app.logger.exception("delete failed")
        return jsonify(error="Memory is unavailable right now."), 503
    audit("admin", "delete_conversation", {"conversation": cid}, "ok")
    return "", 204


@app.get("/api/brain-test")
def brain_test():
    """Open this address while signed in to see which model answers and how fast."""
    if not logged_in():
        return jsonify(error="Not signed in."), 401
    out, t0 = {"provider": PROVIDER}, time.time()
    if PROVIDER == "gemini":
        out["models_tried_in_order"] = gemini_models()[:3]
    try:
        for piece in think_stream([("user", "Reply with the single word: OK")]):
            out.update(ok=True, first_piece_ms=int((time.time() - t0) * 1000), reply=piece[:40])
            break
    except Exception as exc:
        out.update(ok=False, error=str(exc)[:400] if isinstance(exc, BrainError) else type(exc).__name__)
    return jsonify(out)
