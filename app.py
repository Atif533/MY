import hashlib
import hmac
import os
import secrets
import smtplib
import sqlite3
import time
from email.message import EmailMessage
from pathlib import Path

from email_validator import EmailNotValidError, validate_email
from flask import Flask, abort, flash, redirect, render_template, request, url_for


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
DB_PATH = Path(os.environ.get("DATABASE_PATH", "email_verifier.sqlite3"))
TOKEN_TTL_SECONDS = 30 * 60
RATE_WINDOW_SECONDS = 60 * 60
MAX_PER_EMAIL_PER_WINDOW = 3
MAX_PER_IP_PER_WINDOW = 10


def connect_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with connect_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS verification_requests (
                email TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                verified_at INTEGER,
                created_at INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rate_limits (
                rate_key TEXT PRIMARY KEY,
                window_started INTEGER NOT NULL,
                request_count INTEGER NOT NULL
            )
        """)


def opaque_rate_key(value):
    return hmac.new(app.config["SECRET_KEY"].encode(), value.encode(), hashlib.sha256).hexdigest()


def check_rate_limit(conn, key, maximum, now):
    row = conn.execute("SELECT window_started, request_count FROM rate_limits WHERE rate_key = ?", (key,)).fetchone()
    if row is None or now - row["window_started"] >= RATE_WINDOW_SECONDS:
        conn.execute(
            "INSERT OR REPLACE INTO rate_limits(rate_key, window_started, request_count) VALUES (?, ?, 1)",
            (key, now),
        )
        return True
    if row["request_count"] >= maximum:
        return False
    conn.execute("UPDATE rate_limits SET request_count = request_count + 1 WHERE rate_key = ?", (key,))
    return True


def send_verification_email(recipient, token):
    host = os.environ.get("SMTP_HOST")
    sender = os.environ.get("MAIL_FROM")
    if not host or not sender:
        raise RuntimeError("SMTP_HOST and MAIL_FROM must be configured to send verification emails.")

    port = int(os.environ.get("SMTP_PORT", "587"))
    link = url_for("verify", token=token, _external=True)
    message = EmailMessage()
    message["Subject"] = "Verify your email address"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "Use the link below to verify that you can access this email address. "
        f"The link expires in 30 minutes.\n\n{link}\n"
    )

    username = os.environ.get("SMTP_USERNAME")
    password = os.environ.get("SMTP_PASSWORD")
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
            if username:
                smtp.login(username, password or "")
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            if username:
                smtp.login(username, password or "")
            smtp.send_message(message)


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/request-verification")
def request_verification():
    raw_email = request.form.get("email", "").strip()
    try:
        result = validate_email(raw_email, check_deliverability=True)
        email = result.normalized
    except EmailNotValidError:
        flash("Enter a valid email address with a domain that can receive mail.", "error")
        return redirect(url_for("index"))

    now = int(time.time())
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    client_ip = request.remote_addr or "unknown"

    with connect_db() as conn:
        conn.execute("DELETE FROM verification_requests WHERE expires_at < ? AND verified_at IS NULL", (now,))
        email_allowed = check_rate_limit(conn, "email:" + opaque_rate_key(email.lower()), MAX_PER_EMAIL_PER_WINDOW, now)
        ip_allowed = check_rate_limit(conn, "ip:" + opaque_rate_key(client_ip), MAX_PER_IP_PER_WINDOW, now)
        if not (email_allowed and ip_allowed):
            flash("Too many requests. Please wait before trying again.", "error")
            return redirect(url_for("index"))
        conn.execute(
            "INSERT OR REPLACE INTO verification_requests(email, token_hash, expires_at, verified_at, created_at) "
            "VALUES (?, ?, ?, NULL, ?)",
            (email, token_hash, now + TOKEN_TTL_SECONDS, now),
        )

    try:
        send_verification_email(email, token)
    except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
        app.logger.exception("Unable to send verification email")
        flash("Could not send the verification email. Check the app's mail configuration and try again.", "error")
        return redirect(url_for("index"))

    flash("If this address can receive email, a verification link has been sent. Check your inbox.", "success")
    return redirect(url_for("index"))


@app.get("/verify/<token>")
def verify(token):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    now = int(time.time())
    with connect_db() as conn:
        row = conn.execute(
            "SELECT email, expires_at, verified_at FROM verification_requests WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if row is None or row["expires_at"] < now:
            abort(404, description="This verification link is invalid or has expired.")
        if row["verified_at"] is None:
            conn.execute(
                "UPDATE verification_requests SET verified_at = ? WHERE token_hash = ?",
                (now, token_hash),
            )
    return render_template("verified.html", email=row["email"])


@app.get("/status")
def status():
    """Simple liveness endpoint; it does not expose email verification records."""
    return {"status": "ok"}


init_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
