"""Email tool.

* ``LocalDraftProvider`` (LOCAL) — drafts saved as text files under ``data/drafts``; can never send.
* ``ImapSmtpProvider`` (OPTIONAL ONLINE) — real mailbox via stdlib imaplib/smtplib; only built when
  the secrets ``NOVA_EMAIL_HOST``, ``NOVA_EMAIL_USER``, ``NOVA_EMAIL_PASSWORD`` (and ``NOVA_SMTP_HOST``
  for sending) exist.
"""
from __future__ import annotations

import email
import email.utils
import imaplib
import re
import smtplib
import ssl
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from email.header import decode_header, make_header
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.llm.base import ChatMessage, GenerationOptions
from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.security.sandbox import PathGuard, SandboxViolation
from nova.security.secrets import SecretStore
from nova.tools.base import Tool, ToolContext, ToolResult

SECRET_HOST, SECRET_USER, SECRET_PASSWORD, SECRET_SMTP = "NOVA_EMAIL_HOST", "NOVA_EMAIL_USER", "NOVA_EMAIL_PASSWORD", "NOVA_SMTP_HOST"


@dataclass
class EmailSummary:
    id: str
    subject: str
    sender: str
    date: str
    snippet: str = ""

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class Draft:
    id: str
    to: str
    subject: str
    body: str
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class EmailProvider(ABC):
    name = "base"
    can_send = False

    @abstractmethod
    def list_recent(self, limit: int = 5) -> list[EmailSummary]: ...

    @abstractmethod
    def read(self, message_id: str) -> str: ...

    @abstractmethod
    def draft(self, to: str, subject: str, body: str) -> Draft: ...

    @abstractmethod
    def send(self, to: str, subject: str, body: str) -> str: ...

    def list_drafts(self, limit: int = 10) -> list[Draft]:
        return []


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "draft"


class LocalDraftProvider(EmailProvider):
    """Stores drafts as ``data/drafts/<timestamp>-<slug>.txt``. Never sends anything."""

    name = "local-drafts"
    can_send = False

    def __init__(self, drafts_dir: Path, guard: PathGuard) -> None:
        self._dir = guard.resolve(drafts_dir)
        self._guard = guard

    def list_recent(self, limit: int = 5) -> list[EmailSummary]:
        return []  # no mailbox locally; drafts are listed via list_drafts

    def read(self, message_id: str) -> str:
        path = self._guard.resolve(self._dir / f"{message_id}.txt")
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def draft(self, to: str, subject: str, body: str) -> Draft:
        self._dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        draft_id = f"{stamp}-{_slug(subject)}"
        path = self._guard.resolve(self._dir / f"{draft_id}.txt")
        path.write_text(f"To: {to}\nSubject: {subject}\nDate: {datetime.now().isoformat(timespec='seconds')}\n\n{body}\n", encoding="utf-8")
        return Draft(draft_id, to, subject, body, path=str(path))

    def send(self, to: str, subject: str, body: str) -> str:
        raise ConnectionError("No email account is configured, so I can only save drafts.")

    def list_drafts(self, limit: int = 10) -> list[Draft]:
        if not self._dir.exists():
            return []
        out: list[Draft] = []
        for path in sorted(self._dir.glob("*.txt"), reverse=True)[:limit]:
            text = path.read_text(encoding="utf-8", errors="replace")
            head, _, body = text.partition("\n\n")
            meta = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
            out.append(Draft(path.stem, meta.get("To", ""), meta.get("Subject", ""), body.strip(), meta.get("Date", ""), str(path)))
        return out


class ImapSmtpProvider(EmailProvider):
    """OPTIONAL ONLINE — standard IMAP (read) + SMTP (send, STARTTLS/SSL)."""

    name = "imap-smtp"
    can_send = True

    def __init__(self, host: str, user: str, password: str, smtp_host: str | None = None, imap_port: int = 993, smtp_port: int = 587, timeout: float = 15.0) -> None:
        self._host, self._user, self._password = host, user, password
        self._smtp_host = smtp_host or host.replace("imap", "smtp")
        self._imap_port, self._smtp_port, self._timeout = imap_port, smtp_port, timeout
        self._drafts: list[Draft] = []

    @classmethod
    def from_secrets(cls, secrets: SecretStore) -> "ImapSmtpProvider | None":
        host, user, pw = secrets.get(SECRET_HOST), secrets.get(SECRET_USER), secrets.get(SECRET_PASSWORD)
        if not (host and user and pw):
            return None
        return cls(host, user, pw, secrets.get(SECRET_SMTP))

    def _imap(self) -> imaplib.IMAP4_SSL:
        conn = imaplib.IMAP4_SSL(self._host, self._imap_port, timeout=self._timeout)
        conn.login(self._user, self._password)
        return conn

    @staticmethod
    def _hdr(value: str | None) -> str:
        return str(make_header(decode_header(value))) if value else ""

    def list_recent(self, limit: int = 5) -> list[EmailSummary]:
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            _, data = conn.search(None, "ALL")
            ids = data[0].split()[-limit:]
            out: list[EmailSummary] = []
            for mid in reversed(ids):
                _, parts = conn.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])")
                raw = next((p[1] for p in parts if isinstance(p, tuple)), b"")
                msg = email.message_from_bytes(raw)
                out.append(EmailSummary(mid.decode(), self._hdr(msg.get("Subject")), self._hdr(msg.get("From")), msg.get("Date") or ""))
            return out
        finally:
            conn.logout()

    def read(self, message_id: str) -> str:
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            _, parts = conn.fetch(message_id.encode(), "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), b"")
            msg = email.message_from_bytes(raw)
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/plain":
                        return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                return ""
            return msg.get_payload(decode=True).decode(msg.get_content_charset() or "utf-8", "replace")
        finally:
            conn.logout()

    def draft(self, to: str, subject: str, body: str) -> Draft:
        d = Draft(f"mem-{len(self._drafts) + 1}", to, subject, body)
        self._drafts.append(d)
        return d

    def list_drafts(self, limit: int = 10) -> list[Draft]:
        return self._drafts[-limit:]

    def send(self, to: str, subject: str, body: str) -> str:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self._user, to, subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg.set_content(body)
        context = ssl.create_default_context()
        if self._smtp_port == 465:
            with smtplib.SMTP_SSL(self._smtp_host, self._smtp_port, timeout=self._timeout, context=context) as s:
                s.login(self._user, self._password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(self._smtp_host, self._smtp_port, timeout=self._timeout) as s:
                s.starttls(context=context)
                s.login(self._user, self._password)
                s.send_message(msg)
        return msg["Message-ID"] or "sent"


def make_email_provider(config: NovaConfig, secrets: SecretStore, guard: PathGuard) -> EmailProvider:
    real = ImapSmtpProvider.from_secrets(secrets)
    if real is not None:
        return real
    return LocalDraftProvider(config.paths.data_dir / "drafts", guard)


class EmailInput(BaseModel):
    action: Literal["list", "summarize", "read", "draft", "send", "drafts"] = "list"
    to: str | None = None
    subject: str | None = None
    body: str | None = Field(default=None, description="Exact body, or leave empty to let NOVA draft from 'instructions'.")
    instructions: str | None = Field(default=None, description="What the email should say, in your words.")
    message_id: str | None = None
    limit: int = Field(default=5, ge=1, le=20)


class EmailTool(Tool):
    name = "email"
    description = "Summarise recent mail, draft emails with the local model (saved, never sent), or send a draft after confirmation."
    input_model = EmailInput
    risk_level = RiskLevel.LOW
    examples = (
        "draft an email to Priya about rescheduling tomorrow's meeting",
        "summarize my recent emails",
        "write an email to hr asking for my payslip",
        "send the email to ravi",
    )

    def __init__(self, provider: EmailProvider | None = None) -> None:
        self._provider = provider

    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        return RiskLevel.HIGH if params.get("action") == "send" else RiskLevel.LOW

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        if params.get("action") == "send":
            to, subject = params.get("to") or "unknown recipient", params.get("subject") or "(no subject)"
            return ConfirmationRequest(self.name, RiskLevel.HIGH, f"This will send an email to {to} with the subject '{subject}'.",
                                       impact=[f"To: {to}", f"Subject: {subject}"], params=params)
        return None

    def _get_provider(self, ctx: ToolContext) -> EmailProvider:
        if self._provider is None:
            self._provider = make_email_provider(ctx.container.config, ctx.container.secrets, ctx.container.path_guard)
        return self._provider

    def run(self, params: EmailInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        try:
            provider = self._get_provider(ctx)
        except SandboxViolation as e:
            return ToolResult.fail(f"The drafts folder is outside the sandbox. {e}")
        online = provider.can_send
        if params.action in ("list", "summarize"):
            if online and not ctx.container.online.is_connected():
                return ToolResult(success=False, output="Online tools are unavailable, but local features still work.", error="offline", source="online")
            try:
                mails = provider.list_recent(params.limit)
            except Exception as e:  # noqa: BLE001
                return ToolResult(success=False, output="I couldn't reach your mailbox.", error=f"{type(e).__name__}: {e}", source="online" if online else "local")
            if not mails:
                drafts = provider.list_drafts(params.limit)
                if drafts:
                    return ToolResult.ok(f"No mailbox is connected, but you have {len(drafts)} saved draft{'s' if len(drafts) != 1 else ''}. The latest is to {drafts[0].to} about {drafts[0].subject}.",
                                         drafts=[d.to_dict() for d in drafts], mailbox=False)
                return ToolResult.ok("No mailbox is connected and there are no drafts yet.", emails=[], drafts=[], mailbox=False)
            spoken = " ".join(f"From {m.sender.split('<')[0].strip()}: {m.subject}." for m in mails[:3])
            more = f" And {len(mails) - 3} more." if len(mails) > 3 else ""
            return ToolResult(success=True, output=f"You have {len(mails)} recent emails. {spoken}{more}", source="online",
                              data={"emails": [m.to_dict() for m in mails]})
        if params.action == "drafts":
            drafts = provider.list_drafts(params.limit)
            if not drafts:
                return ToolResult.ok("You have no saved drafts.", drafts=[])
            return ToolResult.ok(f"You have {len(drafts)} draft{'s' if len(drafts) != 1 else ''}. The latest is to {drafts[0].to} about {drafts[0].subject}.",
                                 drafts=[d.to_dict() for d in drafts])
        if params.action == "read":
            if not params.message_id:
                return ToolResult.fail("Which email should I read?", needs_clarification=True)
            try:
                text = provider.read(params.message_id)
            except Exception as e:  # noqa: BLE001
                return ToolResult.fail(f"I couldn't open that email. ({type(e).__name__})")
            return ToolResult.ok(text[:400] if text else "That email is empty.", body=text)
        if params.action == "draft":
            return self._draft(params, provider, ctx)
        # send
        if not provider.can_send:
            return ToolResult.fail("No email account is configured, so I can only save drafts. Add NOVA_EMAIL_HOST, NOVA_EMAIL_USER and NOVA_EMAIL_PASSWORD to enable sending.")
        if not ctx.container.online.is_connected():
            return ToolResult(success=False, output="Online tools are unavailable, but local features still work.", error="offline", source="online")
        if not (params.to and params.body):
            return ToolResult.fail("I need a recipient and a body before sending.", needs_clarification=True)
        try:
            msg_id = provider.send(params.to, params.subject or "(no subject)", params.body)
        except Exception as e:  # noqa: BLE001
            return ToolResult(success=False, output="Sending failed.", error=f"{type(e).__name__}: {e}", source="online")
        return ToolResult(success=True, output=f"Sent to {params.to}.", source="online", data={"message_id": msg_id, "to": params.to, "subject": params.subject})

    def _draft(self, params: EmailInput, provider: EmailProvider, ctx: ToolContext) -> ToolResult:
        to = params.to or _extract_recipient(ctx.user_request) or "recipient"
        instructions = params.instructions or params.body or ctx.user_request
        body = params.body
        subject = params.subject
        if not body or not subject:
            user_name = ctx.container.config.personality.user_name or "me"
            messages = [
                ChatMessage("system", "You write short, polite, professional emails. Reply with the subject on the first line prefixed 'Subject: ', then a blank line, then the body. No markdown."),
                ChatMessage("user", f"Write an email to {to} from {user_name}. Instructions: {instructions}"),
            ]
            try:
                resp = ctx.container.llm.provider.chat(messages, GenerationOptions(temperature=0.4))
            except Exception as e:  # noqa: BLE001
                return ToolResult.fail(f"The local model isn't available to draft right now. ({type(e).__name__})")
            gen_subject, gen_body = _split_subject(resp.content)
            subject = subject or gen_subject or "Hello"
            body = body or gen_body or resp.content.strip()
        try:
            draft = provider.draft(to, subject, body)
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"I couldn't save the draft. ({type(e).__name__}: {e})")
        return ToolResult.ok(f"I've drafted an email to {to} with the subject {subject}. It's saved, not sent. Say send when you're ready.",
                             draft=draft.to_dict(), sent=False)


def _split_subject(text: str) -> tuple[str, str]:
    m = re.match(r"\s*subject:\s*(.+?)\n+(.*)$", text, re.I | re.S)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", text.strip()


def _extract_recipient(text: str) -> str | None:
    m = re.search(r"\b(?:to|for)\s+([A-Za-z][\w.'-]*(?:@[\w.-]+)?)", text or "")
    return m.group(1) if m else None


__all__ = ["EmailTool", "EmailProvider", "LocalDraftProvider", "ImapSmtpProvider", "make_email_provider", "Draft", "EmailSummary"]
