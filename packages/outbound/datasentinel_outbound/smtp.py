"""SMTP outbound email sender adapter."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

from datasentinel_application.outbound import OutboundEmailError


class SmtpEmailSender:
    """Send plain-text email via configured SMTP settings (STARTTLS + optional login)."""

    def send(
        self,
        *,
        host: str,
        port: int,
        starttls: bool,
        username: str,
        password: str,
        from_addr: str,
        recipients: list[str],
        subject: str,
        body: str,
    ) -> None:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = from_addr
        message["To"] = ", ".join(recipients)
        message.set_content(body)
        try:
            with smtplib.SMTP(host, port, timeout=10) as smtp:
                if starttls:
                    smtp.starttls()
                if username:
                    smtp.login(username, password)
                smtp.send_message(message)
        except Exception as exc:
            raise OutboundEmailError(exc.__class__.__name__) from exc
