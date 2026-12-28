"""Email on a server where nobody has set up a mail server."""

from django.core.exceptions import ValidationError
from django.core.mail.backends.base import BaseEmailBackend


NOT_SET_UP = (
    "Email is not set up on this server, so nothing was sent. "
    "Whoever looks after the server sets EMAIL_HOST and the lines "
    "under it in .env (RUNBOOK.md, 'Email')."
)


class NotConfiguredBackend(BaseEmailBackend):
    """
    Refuses, in a sentence, rather than trying a mail server that is not
    there. Django's default reaches for one on this machine; in the
    container there is none, and the person who pressed "send" got a
    server error instead of being told what to ask for.
    """

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        raise ValidationError(NOT_SET_UP)


def refuse_unless_set_up():
    """
    Refused in a sentence, once, before a run that mails many (the reminders, the statements, the morning mail):
    with no mail server set up every mail is refused, and that is no one mail's fault to hand back.
    """
    from django.core.mail import get_connection

    if isinstance(get_connection(), NotConfiguredBackend):
        raise ValidationError(NOT_SET_UP)


def sent_or_why(send):
    """
    One mail of a run that mails many, sent by calling `send`: '' when the mail server took it, else what it said.
    An address it refuses (a mailbox gone, a typo it knows) or a connection it drops is that mail's, handed back for
    the run to name; the run goes on. The reminders, the statements and the morning mail each stopped at the first
    refusal, every mail after it with it, and the reminders' API answered a server error (O673); quality's to-do
    mails had this from the start (decisions._mail). smtplib's refusals are OSErrors, an address Django cannot write
    a ValueError; anything else is a fault in the run, not the mail, and is raised. Each is worded as a sentence of
    its own, with no "did not go" in it, for whoever says that around it (deliver's caller, quality's to-do note).
    """
    import smtplib

    def words(text):
        return (text.decode(errors="replace") if isinstance(text, bytes) else str(text)).strip().rstrip(".")

    try:
        send()
    except smtplib.SMTPRecipientsRefused as refused:
        return " ".join(f"The mail server refused {address}: {code} {words(text)}."
                        for address, (code, text) in refused.recipients.items())
    except smtplib.SMTPResponseException as refused:
        return f"The mail server refused it: {refused.smtp_code} {words(refused.smtp_error)}."
    except OSError as failed:
        return f"The connection to the mail server failed: {words(failed) or type(failed).__name__}."
    except ValueError as failed:
        return f"The mail could not be written: {words(failed) or type(failed).__name__}."
    return ""


def recipient_for(party):
    """Where a party's documents go: its primary contact's address, else the party's own."""
    contact = party.primary_contact()
    if contact and contact.email:
        return contact.email
    return party.email or ""


def send_document(document, party, what, *, to=None, subject=None, body=None, user=None, pdf=None,
                  filename=None):
    """
    Mail a document's PDF to its party ("Delivery challan DN-7 from the
    plant"), to `to` or the party's address, and write it in the
    document's history with who it went to. Returns the address used.
    `pdf` is the bytes to attach when the document renders more than one
    paper (an order's proforma), under `filename`.
    """
    from .models import Company

    recipient = to or recipient_for(party)
    if not recipient:
        raise ValidationError(f"{party} has no email address on the party or its primary contact.")
    company = Company.get()
    number = getattr(document, "number", "") or ""
    return deliver(
        document, recipient,
        subject or " ".join(part for part in (what, number, "from", company.name) if part),
        body or (f"Dear {party.name},\n\nPlease find {what.lower()} {number} attached.\n\n"
                 f"Regards,\n{company.name}\n"),
        user=user, what=what,
        attachment=(filename or f"{number or what}.pdf", document.render_pdf() if pdf is None else pdf),
    )


def deliver(document, recipient, subject, body, *, user=None, what="Mail", attachment=None):
    """
    One mail, sent and written in the record's history with who it went
    to: a document's paper (`attachment` is (filename, pdf bytes)), or a
    note with none (a reply to a lead). Returns the address used.

    An address the mail server refuses, or a server it cannot reach, is
    refused in what the server said (sent_or_why), and nothing is written
    as sent: the clerk can mend the address. It answered a server error
    with an error id before, on every document's Send (O675).
    """
    from django.core.mail import EmailMessage

    from .history import EventKind, record

    subject = " ".join((subject or "").split())
    if not recipient:
        raise ValidationError("Say who it goes to: there is no email address.")
    if not subject:
        raise ValidationError({"subject": ["A mail has a subject."]})
    message = EmailMessage(subject=subject, body=body or "", to=[recipient])
    if attachment is not None:
        message.attach(attachment[0], attachment[1], "application/pdf")
    why = sent_or_why(message.send)
    if why:
        raise ValidationError(why)
    record(document, user, EventKind.MAIL, action="send", summary=f"{what} to {recipient}"[:255])
    return recipient
