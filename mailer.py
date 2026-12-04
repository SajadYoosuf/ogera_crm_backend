import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from html import escape
from email_validator import EmailNotValidError, validate_email
from config import (
    APP_LOGIN_URL,
    SMTP_FROM,
    SMTP_FROM_NAME,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_SECURITY,
    SMTP_USER,
)


def _send(message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if SMTP_SECURITY == "ssl":
        server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15, context=context)
    else:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15)
    with server:
        if SMTP_SECURITY == "starttls":
            server.starttls(context=context)
        if SMTP_USER:
            server.login(SMTP_USER, SMTP_PASSWORD)
        server.send_message(message)


_ROLE_ACCESS_BULLETS: dict[str, list[str]] = {
    "admin": [
        "Full system configuration and settings control",
        "User account creation, roles, and permission management",
        "Data management, imports/exports, and system integrity oversight",
        "Visibility across all teams, pipelines, and reports",
    ],
    "manager": [
        "Track and manage leads and customer interactions in one place",
        "Monitor deal progress and sales pipeline in real time",
        "Generate reports and insights to guide planning and strategy",
        "Collaborate effectively with the sales and support teams",
    ],
    "sales_executive": [
        "Your assigned leads and customer contacts",
        "Tools to log calls, meetings, and follow-ups",
        "Your personal sales pipeline and deal tracking",
        "Reports on your own targets and performance",
    ],
}
_DEFAULT_ACCESS_BULLETS = [
    "Access to the features relevant to your role",
    "Tools to manage customer interactions and track progress",
    "Reports and insights to support your work",
]


def _email_header(title: str = "Ogera CRM") -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<body style="margin:0;padding:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:40px 0">
  <tr><td align="center">
    <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;border-radius:10px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,0.08)">
      <tr>
        <td style="background:#09152b;padding:28px 40px">
          <span style="color:#ffffff;font-size:22px;font-weight:700;letter-spacing:0.4px">{escape(title)}</span>
        </td>
      </tr>"""


def _email_footer() -> str:
    return """
      <tr>
        <td style="background:#f9fafb;border-top:1px solid #e5e7eb;padding:20px 40px">
          <p style="margin:0;font-size:12px;color:#9ca3af">
            This is an automated message from <strong style="color:#6b7280">Ogera CRM</strong>.
            Do not reply to this email.
          </p>
        </td>
      </tr>
    </table>
  </td></tr>
</table>
</body>
</html>"""


def send_employee_credentials(name: str, email: str, password: str, role: str, company: str = "") -> dict:
    """Email a new employee their login details and report what happened.

    Never raises. Returns {"sent": bool, "message": str}. `sent=True` means the mail server
    accepted the message: Gmail accepts any recipient and bounces unknown addresses later,
    so only the recipient *domain* can be verified up front.
    """
    if not SMTP_HOST or not SMTP_FROM:
        print(f"[mail] SMTP not configured; credentials email to {email} was NOT sent")
        return {"sent": False, "message": "Email sending is not configured on the server"}

    try:
        validate_email(email, check_deliverability=False)
    except EmailNotValidError as exc:
        print(f"[mail] NOT sending to {email}: {exc}")
        return {"sent": False, "message": f"Credentials email not sent: {exc}"}

    role_label = role.replace("_", " ").title()
    bullets = _ROLE_ACCESS_BULLETS.get(role, _DEFAULT_ACCESS_BULLETS)
    bullets_text = "\n".join(f"  • {b}" for b in bullets)
    bullets_html = "\n".join(
        f'        <li style="margin-bottom:6px">{escape(b)}</li>' for b in bullets
    )
    org_text = f" at {company}" if company else ""
    org_html = f" at <strong>{escape(company)}</strong>" if company else ""

    text = (
        f"Dear {name},\n\n"
        f"You have been added as a {role_label}{org_text} on Ogera CRM.\n"
        "Your login credentials are below — please keep them secure.\n\n"
        f"  Login URL:         {APP_LOGIN_URL}\n"
        f"  Email:             {email}\n"
        f"  Temporary Password:{password}\n\n"
        f"As a {role_label}, you have access to:\n"
        f"{bullets_text}\n\n"
        "Sign in and change your password immediately.\n"
        "If you need help, contact your system administrator.\n\n"
        "— Ogera CRM\n"
    )

    html = (
        _email_header()
        + f"""
      <tr>
        <td style="background:#ffffff;padding:36px 40px">
          <p style="margin:0 0 20px;font-size:16px;color:#111827">Dear <strong>{escape(name)}</strong>,</p>
          <p style="margin:0 0 24px;font-size:15px;color:#374151;line-height:1.6">
            You have been added as a <strong>{escape(role_label)}</strong>{org_html} on
            <strong>Ogera CRM</strong>. Your credentials are below — please keep them confidential.
          </p>

          <!-- Credentials card -->
          <table cellpadding="0" cellspacing="0" width="100%" style="background:#f9fafb;border:1px solid #e5e7eb;border-radius:8px;margin-bottom:28px">
            <tr>
              <td style="padding:20px 24px">
                <table cellpadding="0" cellspacing="0" width="100%">
                  <tr>
                    <td style="padding:8px 0;font-size:13px;color:#6b7280;width:160px;vertical-align:top">Login URL</td>
                    <td style="padding:8px 0;font-size:14px;color:#111827">
                      <a href="{escape(APP_LOGIN_URL)}" style="color:#2563eb;text-decoration:none">{escape(APP_LOGIN_URL)}</a>
                    </td>
                  </tr>
                  <tr>
                    <td style="padding:8px 0;font-size:13px;color:#6b7280;vertical-align:top">Email</td>
                    <td style="padding:8px 0;font-size:14px;color:#111827">{escape(email)}</td>
                  </tr>
                  <tr>
                    <td style="padding:8px 0;font-size:13px;color:#6b7280;vertical-align:top">Temporary Password</td>
                    <td style="padding:8px 0">
                      <code style="font-size:14px;background:#09152b;color:#ffffff;padding:4px 12px;border-radius:4px;letter-spacing:1px">{escape(password)}</code>
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
          </table>

          <p style="margin:0 0 10px;font-size:14px;font-weight:600;color:#111827">Your access as {escape(role_label)}:</p>
          <ul style="margin:0 0 24px;padding-left:20px;color:#374151;font-size:14px;line-height:1.75">
{bullets_html}
          </ul>

          <p style="margin:0;font-size:14px;color:#374151;line-height:1.6">
            Please sign in and <strong>change your password immediately</strong>.
            Contact your system administrator if you need assistance.
          </p>
        </td>
      </tr>"""
        + _email_footer()
    )

    message = EmailMessage()
    message["Subject"] = "Your Ogera CRM Account is Ready — Login Details Inside"
    message["From"] = formataddr((SMTP_FROM_NAME, SMTP_FROM))
    message["To"] = email
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    try:
        _send(message)
    except smtplib.SMTPRecipientsRefused:
        print(f"[mail] recipient refused: {email}")
        return {"sent": False, "message": "The mail server refused this email address"}
    except smtplib.SMTPAuthenticationError:
        print("[mail] SMTP login failed - check SMTP_USER / SMTP_PASSWORD")
        return {"sent": False, "message": "Credentials email not sent: mail server login failed"}
    except Exception as exc:  # noqa: BLE001 - must never break the request
        print(f"[mail] FAILED to send credentials email to {email}: {type(exc).__name__}: {exc}")
        return {"sent": False, "message": "Credentials email not sent: could not reach the mail server"}

    print(f"[mail] credentials email handed to mail server for {email}")
    return {
        "sent": True,
        "message": f"Credentials email sent to {email}. If the address has no mailbox, "
        "the mail provider bounces it to the sender inbox.",
    }


def send_password_reset_code(name: str, email: str, code: str, expires_minutes: int) -> dict:
    """Email a password-reset code. Never raises. Returns {"sent": bool, "message": str}."""
    if not SMTP_HOST or not SMTP_FROM:
        print(f"[mail] SMTP not configured; reset code to {email} was NOT sent")
        return {"sent": False, "message": "Email sending is not configured on the server"}

    try:
        validate_email(email, check_deliverability=False)
    except EmailNotValidError as exc:
        print(f"[mail] NOT sending reset code to {email}: {exc}")
        return {"sent": False, "message": f"Reset code not sent: {exc}"}

    text = (
        f"Hi {name},\n\n"
        f"Use the code below to reset your Ogera CRM password.\n\n"
        f"  Verification Code: {code}\n\n"
        f"This code expires in {expires_minutes} minutes.\n"
        "If you did not request a password reset, you can safely ignore this email.\n\n"
        "— Ogera CRM\n"
    )

    html = (
        _email_header()
        + f"""
      <tr>
        <td style="background:#ffffff;padding:36px 40px">
          <p style="margin:0 0 20px;font-size:16px;color:#111827">Hi <strong>{escape(name)}</strong>,</p>
          <p style="margin:0 0 28px;font-size:15px;color:#374151;line-height:1.6">
            Use the verification code below to reset your <strong>Ogera CRM</strong> password.
          </p>

          <!-- Code block -->
          <table cellpadding="0" cellspacing="0" width="100%" style="margin-bottom:28px">
            <tr>
              <td align="center" style="background:#f9fafb;border:1px solid #e5e7eb;border-radius:8px;padding:28px 24px">
                <p style="margin:0 0 8px;font-size:12px;color:#6b7280;letter-spacing:1px;text-transform:uppercase">Verification Code</p>
                <p style="margin:0;font-size:36px;font-weight:700;letter-spacing:8px;color:#09152b;font-family:monospace">{escape(code)}</p>
              </td>
            </tr>
          </table>

          <p style="margin:0;font-size:14px;color:#6b7280;line-height:1.6">
            This code expires in <strong>{expires_minutes} minutes</strong>.
            If you did not request a password reset, you can safely ignore this email.
          </p>
        </td>
      </tr>"""
        + _email_footer()
    )

    message = EmailMessage()
    message["Subject"] = "Your Ogera CRM Password Reset Code"
    message["From"] = formataddr((SMTP_FROM_NAME, SMTP_FROM))
    message["To"] = email
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    try:
        _send(message)
    except smtplib.SMTPRecipientsRefused:
        print(f"[mail] recipient refused reset code: {email}")
        return {"sent": False, "message": "The mail server refused this email address"}
    except smtplib.SMTPAuthenticationError:
        print("[mail] SMTP login failed - check SMTP_USER / SMTP_PASSWORD")
        return {"sent": False, "message": "Reset code not sent: mail server login failed"}
    except Exception as exc:  # noqa: BLE001 - must never break the request
        print(f"[mail] FAILED to send reset code to {email}: {type(exc).__name__}: {exc}")
        return {"sent": False, "message": "Reset code not sent: could not reach the mail server"}

    print(f"[mail] reset code handed to mail server for {email}")
    return {"sent": True, "message": "Reset code sent"}


def send_password_changed_notice(name: str, email: str) -> dict:
    """Tell an employee that their password was just changed. Never raises. Returns {"sent": bool, "message": str}.

    The change itself is not undone when this fails, so the caller only logs the result.
    """
    if not SMTP_HOST or not SMTP_FROM:
        print(f"[mail] SMTP not configured; password change notice to {email} was NOT sent")
        return {"sent": False, "message": "Email sending is not configured on the server"}

    try:
        validate_email(email, check_deliverability=False)
    except EmailNotValidError as exc:
        print(f"[mail] NOT sending password change notice to {email}: {exc}")
        return {"sent": False, "message": f"Notice not sent: {exc}"}

    text = (
        f"Hi {name},\n\n"
        "The password for your Ogera CRM account was successfully changed.\n\n"
        "If you did not make this change, contact your system administrator immediately.\n\n"
        "— Ogera CRM\n"
    )

    html = (
        _email_header()
        + f"""
      <tr>
        <td style="background:#ffffff;padding:36px 40px">
          <p style="margin:0 0 20px;font-size:16px;color:#111827">Hi <strong>{escape(name)}</strong>,</p>

          <!-- Alert banner -->
          <table cellpadding="0" cellspacing="0" width="100%" style="margin-bottom:24px">
            <tr>
              <td style="background:#fef3c7;border-left:4px solid #f59e0b;border-radius:4px;padding:14px 18px">
                <p style="margin:0;font-size:14px;color:#92400e;font-weight:600">Security Notice</p>
              </td>
            </tr>
          </table>

          <p style="margin:0 0 16px;font-size:15px;color:#374151;line-height:1.6">
            The password for your <strong>Ogera CRM</strong> account was successfully changed.
          </p>
          <p style="margin:0;font-size:14px;color:#374151;line-height:1.6">
            If you did not make this change, please contact your system administrator
            <strong>immediately</strong> to secure your account.
          </p>
        </td>
      </tr>"""
        + _email_footer()
    )

    message = EmailMessage()
    message["Subject"] = "Security Notice: Your Ogera CRM Password Was Changed"
    message["From"] = formataddr((SMTP_FROM_NAME, SMTP_FROM))
    message["To"] = email
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    try:
        _send(message)
    except Exception as exc:  # noqa: BLE001 - must never break the password change
        print(f"[mail] FAILED to send password change notice to {email}: {type(exc).__name__}: {exc}")
        return {"sent": False, "message": "Notice not sent: could not reach the mail server"}

    print(f"[mail] password change notice handed to mail server for {email}")
    return {"sent": True, "message": "Notice sent"}
