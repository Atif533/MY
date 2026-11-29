# Email address verification demo

A small Flask app that checks email syntax and domain mail configuration, then verifies inbox access by sending a short-lived, one-time confirmation link.

## What it can and cannot verify

- `email-validator` checks address syntax and DNS deliverability configuration (such as MX records).
- A successful link click verifies that someone could access the inbox at that time.
- DNS checks cannot prove that a particular mailbox exists. SMTP probing is intentionally not used; it is unreliable and can be abusive.
- There is no universal way to determine whether an email domain is "paid" or "free." That classification requires a domain list or an external data provider and is not included.

## Run locally

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export SECRET_KEY="replace-with-a-long-random-secret"
export SMTP_HOST="smtp.example.com"
export SMTP_PORT="587"
export SMTP_USERNAME="your-smtp-user"
export SMTP_PASSWORD="your-smtp-password"
export MAIL_FROM="verify@example.com"
python app.py
```

Open http://127.0.0.1:5000. For the link in the email to work, configure the app's externally reachable base URL through your deployment/proxy setup; Flask generates links from the incoming request host. Do not expose the development server directly to the internet.

Port 465 uses SMTP over SSL. Other configured ports use STARTTLS. Leave `SMTP_USERNAME` and `SMTP_PASSWORD` unset only if your SMTP relay allows unauthenticated sending.

The SQLite database defaults to `email_verifier.sqlite3`; set `DATABASE_PATH` to change it. Configure a stable, secret `SECRET_KEY` so rate-limit identifiers remain consistent across restarts. Verification tokens are stored as hashes and expire after 30 minutes. The app applies basic per-address and per-IP hourly limits; use additional rate limiting, monitoring, and abuse controls before public production deployment.
