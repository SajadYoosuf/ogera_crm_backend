# Password reset: send the code email in the background

Related app change: `ogera_crm_mobile` (3-step reset flow and 60 s timeout for the request call).

## What changed

- `routes/password_reset.py`
  - `POST /auth/password-reset/request` now commits the new code and returns its reply. The email is sent by a FastAPI background task (`_send_reset_email`) after the reply goes out.
  - Previously the email was sent before the commit, and the reply waited for SMTP. In production that took about 20 s, and the mobile app timed out at 15 s.
  - If the email fails, the failure is logged (`REQUEST CODE — email not sent`). The request still returns 200 and the code row stays valid until it expires.
  - The 503 "could not send" response is gone. The 503 for a failed DB commit and the DB-unavailable 503 remain.
  - An email with no active account now gets **404** "No account was found for this email address." Before, it got the same 200 as a real account, so the app showed "code sent" and no email was ever sent. This was the cause of the missing emails.

## Access / data impact

- No role or permission change. No migration. No live data written differently: the `password_reset_codes` row is still written, only the email timing moved.
- Behaviour change for clients: a mail failure no longer shows up as an error in the app. The user will not get the email and must press "Resend code".
- Security trade-off: the 404 reveals whether an email has an account (account enumeration). This was a deliberate choice to make the flow usable, and the owner accepted it.

## Verification

- `py_compile` of `routes/password_reset.py`: passed.
- Module import with the project venv: passed.
- Ad-hoc ASGI run with the DB and SMTP mocked (scratch script, not committed): the response body was sent at about 0.08 s, and the mailer ran after it (2 s simulated SMTP). The mailer received the right name, email, 6-digit code and 10-minute TTL.
- Not run: a real Postgres session, a real SMTP send, or the mobile app against this server. The repo has no pytest suite yet.

## Known issues or not done yet

- A failed email is invisible to the user. Options if this matters: a retry in the background task, or an admin alert on repeated failures.
- No test file was added (the backend has no test suite yet).
- Not committed.
