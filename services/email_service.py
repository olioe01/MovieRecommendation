"""E-mail-küldés a belépési kódokhoz.

Elsődlegesen a Brevo HTTPS API-ja (a felhős tárhelyek – pl. Hugging Face Spaces – gyakran
tiltják az SMTP-portokat), másodlagosan hagyományos SMTP.

Környezeti változók:
  BREVO_API_KEY            – Brevo API-kulcs (xkeysib-…)
  MAIL_FROM                – feladó címe (a Brevóban megerősített cím)
  MAIL_FROM_NAME           – feladó neve (alapértelmezés: Filmajánló)
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD – SMTP esetén
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

import requests

logger = logging.getLogger(__name__)


class EmailError(RuntimeError):
    pass


def email_configured() -> bool:
    return bool(os.getenv("BREVO_API_KEY") or os.getenv("SMTP_HOST")) and bool(os.getenv("MAIL_FROM"))


def send_email(to: str, subject: str, text: str, html: str | None = None) -> None:
    sender = os.getenv("MAIL_FROM", "").strip()
    sender_name = os.getenv("MAIL_FROM_NAME", "Filmajánló").strip()
    if not sender:
        raise EmailError("Nincs beállítva feladó (MAIL_FROM).")
    api_key = os.getenv("BREVO_API_KEY", "").strip()
    if api_key:
        response = requests.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={"api-key": api_key, "accept": "application/json", "content-type": "application/json"},
            json={"sender": {"email": sender, "name": sender_name}, "to": [{"email": to}],
                  "subject": subject, "textContent": text, "htmlContent": html or f"<p>{text}</p>"},
            timeout=20,
        )
        if response.status_code >= 300:
            logger.error("Brevo hiba %s: %s", response.status_code, response.text[:300])
            raise EmailError("Az e-mailt nem sikerült elküldeni.")
        return
    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        raise EmailError("Nincs beállítva e-mail-küldés (BREVO_API_KEY vagy SMTP_HOST).")
    port = int(os.getenv("SMTP_PORT", "587"))
    msg = EmailMessage()
    msg["From"] = f"{sender_name} <{sender}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20) as smtp:
                smtp.login(os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASSWORD", ""))
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASSWORD", ""))
                smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("SMTP hiba: %s", exc)
        raise EmailError("Az e-mailt nem sikerült elküldeni.") from exc
