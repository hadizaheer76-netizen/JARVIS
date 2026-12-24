import os
import time
from collections import deque

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from flask import Flask, jsonify, redirect, request, send_from_directory, session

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

# The admin password lives only in the host's secret settings.
# It is hashed with Argon2 when the server starts and never stored as plain text.
hasher = PasswordHasher()
ADMIN_HASH = hasher.hash(os.environ["ADMIN_PASSWORD"])

# Brute-force protection: limit failed logins per address and overall.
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
            return page.replace("{{msg}}", "Too many attempts. Wait 15 minutes."), 429
        password = request.form.get("password", "")[:200]
        try:
            hasher.verify(ADMIN_HASH, password)
        except VerifyMismatchError:
            record_fail(ip)
            return page.replace("{{msg}}", "Wrong password."), 401
        session.clear()
        session["auth"] = True
        session.permanent = True
        return redirect("/")
    return page.replace("{{msg}}", "")


@app.post("/logout")
def logout():
    session.clear()
    return redirect("/login")


@app.post("/api/chat")
def chat():
    if not logged_in():
        return jsonify(error="Not signed in."), 401
    data = request.get_json(silent=True) or {}
    text = str(data.get("message", "")).strip()[:4000]
    if not text:
        return jsonify(error="Empty message."), 400
    # Stage 3 connects the Claude API here.
    return jsonify(reply="Jarvis is online, but the brain is not connected yet. I received: " + text)
