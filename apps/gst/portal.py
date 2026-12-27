"""
The e-invoice and the e-way bill sent through the GSP (gsp.py), with every
request and answer kept on the document (PortalExchange).

**Never two IRNs for one document** (audit shape 5). A call that timed out
may have been accepted: the portal acted and the answer was lost. So the
next try never generates first. While the last generation of a document is
unanswered (timed out, or lost: sent and never come back), the next try asks
the portal for what it holds by the document's type, number and date, and
keeps that; only "nothing for that document" lets it generate. The portal's
own duplicate refusal (2150 for an IRN, 604 for an e-way bill) is asked the
same way. The same holds for a cancellation, an extension and a change of
vehicle: unanswered, the next try asks the portal first.

**One at a time, and no lock across the network.** A send is decided under
the document's row lock, and the exchange it makes is committed before the
call: the next caller sees it in flight and is refused in words. The call
itself is made holding nothing (a lock here holds the company's numbering
row, so a slow portal would stop every posting in the plant). The answer is
kept under the lock again. A send unanswered for longer than STALE_AFTER is
taken as lost, and asked about, never resent blind.

**By hand or through the GSP, not both.** The hand path (build the payload,
upload it on the portal, record the answer) stays for a plant with no GSP
and for the day the GSP is down. A document recorded by hand is not then
sent through the adapter, and one sent through the adapter is not recorded
by hand: the adapter's own by-document question is how an IRN made by hand
after a timeout is found and kept. `way()` says which a document went.

**A refusal is kept and said.** The portal's codes and words are kept on
the exchange and shown on the document's screen; the request refused stays
beside them.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import AuditModel, lock_rows

from . import gsp

STALE_AFTER = datetime.timedelta(minutes=5)
HAND, PORTAL = "hand", "portal"


class Operation(models.TextChoices):
    GENERATE_IRN = "generate_irn", "Register the invoice"
    IRN_BY_DOCUMENT = "irn_by_document", "Ask the portal for the document's IRN"
    CANCEL_IRN = "cancel_irn", "Cancel the IRN"
    IRN_STATUS = "irn_status", "Ask the portal whether the IRN is cancelled"
    GENERATE_EWB = "generate_ewb", "Generate the e-way bill"
    EWB_BY_DOCUMENT = "ewb_by_document", "Ask the portal for the document's e-way bill"
    CANCEL_EWB = "cancel_ewb", "Cancel the e-way bill"
    EXTEND_EWB = "extend_ewb", "Extend the e-way bill"
    UPDATE_VEHICLE = "update_vehicle", "Change the vehicle (Part B)"
    EWB_STATUS = "ewb_status", "Ask the portal how the e-way bill stands"


class Outcome(models.TextChoices):
    SENT = "sent", "Sent, not answered yet"
    ACCEPTED = "accepted", "Accepted"
    FOUND = "found", "Found on the portal"
    NOT_FOUND = "not_found", "Not on the portal"
    REFUSED = "refused", "Refused by the portal"
    TIMED_OUT = "timed_out", "No answer in time"
    LOST = "lost", "No answer: the call never came back"
    NOT_KEPT = "not_kept", "Answered, not kept here"


UNANSWERED = (Outcome.SENT, Outcome.TIMED_OUT, Outcome.LOST)


class PortalExchange(AuditModel):
    """One request to the portal through the GSP and what came back, kept on its document as it was."""

    einvoice = models.ForeignKey("gst.EInvoice", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="exchanges", editable=False)
    eway_bill = models.ForeignKey("gst.EwayBill", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="exchanges", editable=False)
    operation = models.CharField(max_length=24, choices=Operation.choices, editable=False)
    provider = models.CharField(max_length=32, editable=False, help_text="The GSP it went through.")
    request = models.JSONField(editable=False, help_text="What was sent, without any credential.")
    response = models.JSONField(null=True, blank=True, editable=False,
                                help_text="What came back, as the GSP gave it, without any credential.")
    read = models.JSONField(null=True, blank=True, editable=False,
                            help_text="What this system read from the answer: the IRN, the number, the times.")
    outcome = models.CharField(max_length=16, choices=Outcome.choices, editable=False)
    codes = models.JSONField(default=list, editable=False, help_text="The portal's error codes, with its words.")
    words = models.TextField(blank=True, editable=False, help_text="What the outcome means, in words.")
    sent_at = models.DateTimeField(editable=False)
    answered_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["sent_at", "pk"]
        verbose_name = "portal exchange"
        constraints = [models.CheckConstraint(
            check=(Q(einvoice__isnull=False) & Q(eway_bill__isnull=True))
            | (Q(einvoice__isnull=True) & Q(eway_bill__isnull=False)), name="portal_exchange_one_document")]

    def __str__(self):
        return f"{self.get_operation_display()}: {self.get_outcome_display()}"

    def save(self, *args, **kwargs):
        if self.pk and PortalExchange.objects.filter(pk=self.pk).exclude(outcome=Outcome.SENT).exists():
            raise ValidationError("What the portal answered is kept as it was.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A request to the portal and its answer are kept: they are what the portal was told.")

    def finish(self, outcome, answer=None, words=""):
        """Keep the answer, once."""
        self.outcome, self.words, self.answered_at = outcome, words, timezone.now()
        if answer is not None:
            self.response, self.codes, self.read = gsp.kept(answer.raw), gsp.kept(answer.codes), gsp.kept(answer.data)
        self.save(update_fields=["outcome", "words", "answered_at", "response", "codes", "read", "updated_at"])
        return self

    def as_row(self):
        return {"id": self.pk, "operation": self.operation, "operation_label": self.get_operation_display(),
                "outcome": self.outcome, "outcome_label": self.get_outcome_display(), "codes": self.codes,
                "words": self.words, "provider": self.provider, "sent_at": self.sent_at,
                "answered_at": self.answered_at, "request": self.request, "response": self.response,
                "read": self.read}


def way(record):
    """HAND, PORTAL or "" (neither yet): how a document went to the portal."""
    if record.pk and record.exchanges.exists():
        return PORTAL
    done = getattr(record, "irn", None) or getattr(record, "number", None) or getattr(record, "cancel_payload", None)
    return HAND if done else ""


def refuse_by_hand(record, doing):
    """A document that went through the GSP is not then done by hand (module docstring)."""
    if record.pk and record.exchanges.exists():
        raise ValidationError(
            f"{_name(record)} went to the portal through the GSP, so it is not {doing} by hand: what the portal "
            "holds is asked from here (the GSP asks by the document first), so the two never part.")


def _refuse_through_the_gsp(record, doing):
    if way(record) == HAND:
        raise ValidationError(
            f"{_name(record)} was done by hand on the portal, so it is not {doing} through the GSP: do it on the "
            "portal and record the answer here, as before.")


def _name(record):
    from .einvoice import EInvoice

    return (f"{record.invoice.number}'s e-invoice" if isinstance(record, EInvoice)
            else f"E-way bill {record.number}" if record.number else f"The e-way bill for {record.document().number}")


def _provider():
    provider = gsp.provider()
    if provider is None:
        raise ValidationError("No GSP is set up, so nothing is sent from here: upload the payload on the portal and "
                              "record its answer.")
    return provider


def _refuse_in_flight(record):
    """Refused while a send is unanswered and fresh; one unanswered too long is taken as lost."""
    now = timezone.now()
    for exchange in record.exchanges.filter(outcome=Outcome.SENT):
        if now - exchange.sent_at < STALE_AFTER:
            raise ValidationError(
                f"{exchange.get_operation_display()} went to the portal at "
                f"{timezone.localtime(exchange.sent_at):%H:%M:%S} and is not answered yet. Wait for it, then look "
                "again: the next try asks the portal what it holds first.")
        exchange.finish(Outcome.LOST, words="No answer came back. The portal may have acted: the next try asks it "
                                            "first.")


def unanswered(record, operations):
    """Whether the latest of `operations` on the record is unanswered: what the portal did is then not known."""
    latest = record.exchanges.filter(operation__in=operations).order_by("-sent_at", "-pk").first()
    return latest is not None and latest.outcome in UNANSWERED


def _send(record, operation, provider, request):
    """The exchange in flight, made under the record's lock (the caller holds it) and committed before the call."""
    field = "einvoice" if record._meta.model_name == "einvoice" else "eway_bill"
    exchange = PortalExchange.objects.create(**{field: record}, operation=operation, provider=provider.name,
                                             request=gsp.kept(request), outcome=Outcome.SENT,
                                             sent_at=timezone.now())
    return exchange


def _call(exchange, call):
    try:
        return call()
    except gsp.PortalTimeout:
        return None
    except Exception:
        with transaction.atomic():
            exchange.finish(Outcome.LOST, words="The call failed here before any answer came. The portal may have "
                                                "acted: the next try asks it first.")
        raise


TIMED_OUT_WORDS = ("The portal did not answer in time. It may have acted all the same: the next try asks it what it "
                   "holds for the document before anything is sent again.")


def _refused_words(answer, doing):
    return f"The portal refused to {doing}: {answer.words()}."


def _keep(exchange, outcome, answer, keep):
    """
    Keep `answer` on the document by `keep()`, in a savepoint: refused here (another document's QR, a date before
    the document), the exchange says so and the document is left as it was.
    """
    try:
        with transaction.atomic():
            keep()
    except ValidationError as refused:
        words = "The portal answered, and it is not kept here: " + " ".join(refused.messages)
        exchange.finish(Outcome.NOT_KEPT, answer, words=words)
        return words
    exchange.finish(outcome, answer)
    return ""


def _document_key(payload, kind):
    """(type, number, date) the portal keys a document by, from what was sent."""
    if kind == "irn":
        doc = payload["DocDtls"]
        return doc["Typ"], doc["No"], gsp._parse_day(doc["Dt"])
    return payload["docType"], payload["docNo"], gsp._parse_day(payload["docDate"])


# -- The e-invoice -------------------------------------------------------------------------------------------------

def register_einvoice(record):
    """
    Register the invoice through the GSP: its IRN, acknowledgement and signed QR kept as record() keeps a hand
    answer, checked against the payload. Refused in words where the portal refused, or did not answer.
    """
    from .einvoice import EInvoice

    provider = _provider()
    by_document = False
    for _attempt in range(3):
        with transaction.atomic():
            record = _held(EInvoice, record)
            if record.irn:
                raise ValidationError(f"{record.invoice.number} is already registered as {record.irn}.")
            _refuse_through_the_gsp(record, "registered")
            _refuse_in_flight(record)
            by_document = by_document or unanswered(record, (Operation.GENERATE_IRN, Operation.IRN_BY_DOCUMENT))
            payload = record.payload
            if by_document:
                doc_type, number, day = _document_key(payload, "irn")
                exchange = _send(record, Operation.IRN_BY_DOCUMENT, provider,
                                 {"doctype": doc_type, "docnum": number, "docdate": day})
            else:
                exchange = _send(record, Operation.GENERATE_IRN, provider, payload)
        if by_document:
            answer = _call(exchange, lambda: provider.irn_by_document(doc_type, number, day))
        else:
            answer = _call(exchange, lambda: provider.generate_irn(payload))
        refusal, again = _answered_irn(record, exchange, answer, by_document)
        if refusal:
            raise ValidationError(refusal)
        if not again:
            return EInvoice.objects.get(pk=record.pk)
        # Asked by document and not there: generate. Refused as a duplicate: ask by document.
        by_document = not by_document
    raise ValidationError("The portal's answers went round without settling; look at the exchanges below.")


def _held(model, record):
    held = model.objects.get(pk=record.pk)
    lock_rows(held)
    return held


def _answered_irn(record, exchange, answer, by_document):
    """(refusal in words or "", whether to ask again the other way)."""
    from .einvoice import EInvoice

    with transaction.atomic():
        record = _held(EInvoice, record)
        if answer is None:
            exchange.finish(Outcome.TIMED_OUT, words=TIMED_OUT_WORDS)
            return TIMED_OUT_WORDS, False
        if answer.outcome == gsp.NOT_FOUND:
            exchange.finish(Outcome.NOT_FOUND, answer, words="The portal holds no IRN for this document: it is "
                                                             "registered now.")
            return "", True
        if answer.outcome == gsp.REFUSED:
            if not by_document and answer.has_code(gsp.DUPLICATE_IRN_CODES):
                exchange.finish(Outcome.REFUSED, answer, words="The portal holds this document already: its IRN "
                                                               "is asked for by the document.")
                return "", True
            words = _refused_words(answer, "register it")
            exchange.finish(Outcome.REFUSED, answer, words=words + " Correct what it names and register again.")
            return words, False
        data = answer.data
        if data.get("status") == "CNL":
            words = (f"The portal holds IRN {data.get('irn')} for {record.invoice.number}, cancelled. A cancelled "
                     "invoice's number is not registered again: invoice the supply under a new number.")
            exchange.finish(Outcome.NOT_KEPT, answer, words=words)
            return words, False
        outcome = Outcome.FOUND if by_document else Outcome.ACCEPTED
        refused = _keep(exchange, outcome, answer, lambda: record.record(
            data.get("irn"), data.get("ack_number"), data.get("ack_date"), data.get("signed_qr") or "",
            channel=PORTAL))
        return refused, False


def cancel_einvoice(record, reason, remarks="", now=None, follow=True):
    """
    Cancel the IRN through the GSP, within the portal's 24 hours (refused in words past them, before anything is
    sent), and follow it in the books by the full credit note record_cancellation() posts. A cancellation the
    portal made and the books could not follow (something settled the invoice meanwhile) is followed by the next
    call, without asking the portal again.

    With `follow` False the portal is asked and its answer kept, and the books wait: as by hand, the GST Officer
    cancels the IRN and whoever posts invoices posts the credit note (follow_einvoice_cancellation), so neither
    right alone cancels an invoice at the portal and in the books (review of w3-gst).
    """
    from .einvoice import EInvoice

    provider = _provider()
    status_first = False
    for _attempt in range(3):
        with transaction.atomic():
            record = _held(EInvoice, record)
            if record.cancelled_at is not None:
                raise ValidationError(f"{record.invoice.number}'s IRN was cancelled on "
                                      f"{timezone.localtime(record.cancelled_at):%d %b %Y %H:%M}.")
            _refuse_through_the_gsp(record, "cancelled")
            _refuse_in_flight(record)
            made = _cancelled_on_the_portal(record)
            if made is None:
                status_first = status_first or unanswered(record, (Operation.CANCEL_IRN, Operation.IRN_STATUS))
                if status_first:
                    doc_type, number, day = _document_key(record.payload, "irn")
                    exchange = _send(record, Operation.IRN_STATUS, provider,
                                     {"doctype": doc_type, "docnum": number, "docdate": day})
                else:
                    request = record.cancellation(reason, remarks, now, channel=PORTAL)
                    exchange = _send(record, Operation.CANCEL_IRN, provider, request)
        if made is not None:
            if not follow:
                raise ValidationError(_awaiting_the_books(record, made))
            return _follow_cancellation(record, made)
        if status_first:
            answer = _call(exchange, lambda: provider.irn_by_document(doc_type, number, day))
        else:
            answer = _call(exchange, lambda: provider.cancel_irn(request["Irn"], request["CnlRsn"], request["CnlRem"]))
        with transaction.atomic():
            record = _held(EInvoice, record)
            if answer is None:
                exchange.finish(Outcome.TIMED_OUT, words=TIMED_OUT_WORDS)
                refusal = TIMED_OUT_WORDS
            elif answer.outcome != gsp.ACCEPTED and answer.outcome != gsp.FOUND:
                refusal = _refused_words(answer, "cancel the IRN")
                exchange.finish(Outcome.REFUSED, answer, words=refusal)
            elif status_first and answer.data.get("status") != "CNL":
                exchange.finish(Outcome.FOUND, answer, words="The portal holds the IRN as registered: the "
                                                             "cancellation is sent.")
                refusal, status_first = None, False
            else:
                exchange.finish(Outcome.FOUND if status_first else Outcome.ACCEPTED, answer,
                                words="The portal cancelled the IRN: the books follow it by a full credit note.")
                refusal = ""
        if refusal is None:
            continue
        if refusal:
            raise ValidationError(refusal)
        if not follow:
            return EInvoice.objects.get(pk=record.pk)
        return _follow_cancellation(record, exchange)
    raise ValidationError("The portal's answers went round without settling; look at the exchanges below.")


def awaiting_the_books(record):
    """Whether the portal cancelled `record`'s IRN and the books have not followed it by the credit note yet."""
    return bool(record.cancelled_at is None and record.cancel_payload and _cancelled_on_the_portal(record))


def _awaiting_the_books(record, exchange):
    cancelled_at = gsp.portal_moment((exchange.read or {}).get("cancelled_at")) or exchange.answered_at
    return (f"The portal cancelled IRN {record.irn[:12]}... at {timezone.localtime(cancelled_at):%d %b %Y %H:%M}; "
            "the books follow it once whoever posts invoices posts the credit note.")


def follow_einvoice_cancellation(record):
    """
    The books follow a cancellation the portal made through the GSP: the full credit note record_cancellation()
    posts, at the portal's time, without asking the portal again. The second half of cancel_einvoice(follow=False),
    for whoever posts invoices. Refused while the portal has not cancelled the IRN, and once the books follow it.
    """
    from .einvoice import EInvoice

    with transaction.atomic():
        record = _held(EInvoice, record)
        if record.cancelled_at is not None:
            raise ValidationError(f"{record.invoice.number}'s IRN was cancelled on "
                                  f"{timezone.localtime(record.cancelled_at):%d %b %Y %H:%M}, and the books follow it.")
        made = _cancelled_on_the_portal(record)
        if made is None:
            raise ValidationError(f"The portal has not cancelled {record.invoice.number}'s IRN: the GST Officer "
                                  "cancels it through the GSP first.")
    return _follow_cancellation(record, made)


def _cancelled_on_the_portal(record):
    """The exchange in which the portal said the IRN is cancelled, or None."""
    for exchange in record.exchanges.filter(operation__in=(Operation.CANCEL_IRN, Operation.IRN_STATUS),
                                            outcome__in=(Outcome.ACCEPTED, Outcome.FOUND)).order_by("-sent_at", "-pk"):
        if exchange.operation == Operation.CANCEL_IRN or (exchange.read or {}).get("status") == "CNL":
            return exchange
    return None


def _follow_cancellation(record, exchange):
    """The books follow a cancellation the portal made: record_cancellation() at the portal's time."""
    from .einvoice import EInvoice

    cancelled_at = gsp.portal_moment((exchange.read or {}).get("cancelled_at")) or exchange.answered_at
    record = EInvoice.objects.get(pk=record.pk)
    try:
        record.record_cancellation(cancelled_at, channel=PORTAL)
    except ValidationError as refused:
        raise ValidationError(
            f"The portal cancelled IRN {record.irn[:12]}... at {timezone.localtime(cancelled_at):%d %b %Y %H:%M}, "
            "and the books have not followed yet: " + " ".join(refused.messages)
            + " Put that right and ask again: the portal is not asked again, the books follow it.")
    return EInvoice.objects.get(pk=record.pk)


# -- The e-way bill ------------------------------------------------------------------------------------------------

def generate_eway_bill(bill):
    """Generate the e-way bill through the GSP: its number and validity kept as record() keeps a hand answer."""
    from .ewaybill import EwayBill

    provider = _provider()
    by_document = False
    for _attempt in range(3):
        with transaction.atomic():
            bill = _held(EwayBill, bill)
            if bill.cancelled_at is not None:
                raise ValidationError(f"{_name(bill)} is cancelled; prepare another.")
            if bill.number:
                raise ValidationError(f"This is already e-way bill {bill.number}.")
            _refuse_through_the_gsp(bill, "generated")
            _refuse_in_flight(bill)
            by_document = by_document or unanswered(bill, (Operation.GENERATE_EWB, Operation.EWB_BY_DOCUMENT))
            payload = bill.payload
            if by_document:
                doc_type, number, day = _document_key(payload, "ewb")
                exchange = _send(bill, Operation.EWB_BY_DOCUMENT, provider,
                                 {"docType": doc_type, "docNo": number, "docDate": day})
            else:
                exchange = _send(bill, Operation.GENERATE_EWB, provider, payload)
        if by_document:
            answer = _call(exchange, lambda: provider.eway_bill_by_document(doc_type, number, day))
        else:
            answer = _call(exchange, lambda: provider.generate_eway_bill(payload))
        with transaction.atomic():
            bill = _held(EwayBill, bill)
            again, refusal = False, ""
            if answer is None:
                exchange.finish(Outcome.TIMED_OUT, words=TIMED_OUT_WORDS)
                refusal = TIMED_OUT_WORDS
            elif answer.outcome == gsp.NOT_FOUND:
                exchange.finish(Outcome.NOT_FOUND, answer, words="The portal holds no e-way bill for this "
                                                                 "document: it is generated now.")
                again = True
            elif answer.outcome == gsp.REFUSED and not by_document and answer.has_code(gsp.DUPLICATE_EWB_CODES):
                exchange.finish(Outcome.REFUSED, answer, words="The portal holds an e-way bill for this document "
                                                               "already: it is asked for by the document.")
                again = True
            elif answer.outcome == gsp.REFUSED:
                refusal = _refused_words(answer, "generate it")
                exchange.finish(Outcome.REFUSED, answer, words=refusal + " Correct what it names and generate "
                                                                         "again.")
            elif answer.data.get("status") == "CNL":
                refusal = (f"The portal holds e-way bill {answer.data.get('number')} for this document, cancelled. "
                           "Generate again once that is looked into on the portal.")
                exchange.finish(Outcome.NOT_KEPT, answer, words=refusal)
            else:
                data = answer.data
                refusal = _keep(exchange, Outcome.FOUND if by_document else Outcome.ACCEPTED, answer,
                                lambda: bill.record(data.get("number"), data.get("generated_at"),
                                                    data.get("valid_until"), channel=PORTAL))
        if refusal:
            raise ValidationError(refusal)
        if not again:
            return EwayBill.objects.get(pk=bill.pk)
        by_document = not by_document
    raise ValidationError("The portal's answers went round without settling; look at the exchanges below.")


def _ewb_step(bill, operation, provider, check, call, keep, status_keep):
    """
    One change to a generated e-way bill through the GSP (cancel, extend, change vehicle): `check()` builds the
    request under the bill's lock and refuses in words; `call(request)` asks the portal; `keep(request, data)`
    writes what it did. Unanswered last time, the portal is asked how the bill stands first, and `status_keep(
    request, data)` says whether that already shows the change (kept, then) or not (sent again).
    """
    from .ewaybill import EwayBill

    status_first = False
    for _attempt in range(3):
        with transaction.atomic():
            bill = _held(EwayBill, bill)
            if not bill.number:
                raise ValidationError("It was never generated; there is nothing on the portal to change.")
            _refuse_through_the_gsp(bill, "changed")
            _refuse_in_flight(bill)
            request = check(bill)
            status_first = status_first or unanswered(bill, (operation, Operation.EWB_STATUS))
            if status_first:
                doc_type, number, day = _document_key(bill.payload, "ewb")
                exchange = _send(bill, Operation.EWB_STATUS, provider,
                                 {"docType": doc_type, "docNo": number, "docDate": day})
            else:
                exchange = _send(bill, operation, provider, request)
        if status_first:
            answer = _call(exchange, lambda: provider.eway_bill_by_document(doc_type, number, day))
        else:
            answer = _call(exchange, lambda: call(request))
        with transaction.atomic():
            bill = _held(EwayBill, bill)
            refusal = ""
            if answer is None:
                exchange.finish(Outcome.TIMED_OUT, words=TIMED_OUT_WORDS)
                refusal = TIMED_OUT_WORDS
            elif answer.outcome in (gsp.REFUSED, gsp.NOT_FOUND):
                refusal = _refused_words(answer, Operation(operation).label.lower())
                exchange.finish(Outcome.REFUSED, answer, words=refusal)
            elif status_first and not status_keep(request, answer.data):
                exchange.finish(Outcome.FOUND, answer, words="The portal does not show it done: it is sent.")
                status_first = False
                refusal = None
            else:
                refusal = _keep(exchange, Outcome.FOUND if status_first else Outcome.ACCEPTED, answer,
                                lambda: keep(bill, request, answer.data, exchange))
        if refusal is None:
            continue
        if refusal:
            raise ValidationError(refusal)
        return EwayBill.objects.get(pk=bill.pk)
    raise ValidationError("The portal's answers went round without settling; look at the exchanges below.")


def cancel_eway_bill(bill, reason, remarks="", now=None):
    """Cancel through the GSP, within 24 hours of generation (refused in words past them, before sending)."""
    provider = _provider()

    def check(held):
        return held.cancellation_request(reason, remarks, now or timezone.now())

    def keep(held, request, data, exchange):
        held.keep_cancellation(request["cancelRsnCode"], request["cancelRmrk"],
                               data.get("cancelled_at") or exchange.sent_at)

    return _ewb_step(bill, Operation.CANCEL_EWB, provider, check,
                     lambda request: provider.cancel_eway_bill(request["ewbNo"], request["cancelRsnCode"],
                                                               request["cancelRmrk"]),
                     keep, lambda request, data: data.get("status") == "CNL")


def extend_eway_bill(bill, **given):
    """Extend through the GSP, within 8 hours either side of its expiry: the portal's new validity kept."""
    provider = _provider()

    def check(held):
        return held.extension_request(now=timezone.now(), **given)

    def keep(held, request, data, exchange):
        held.keep_extension(request, data.get("updated_at") or exchange.sent_at, data.get("valid_until"), exchange)

    def done(request, data):
        current = request.get("_valid_until_now")
        return bool(data.get("valid_until") and current and gsp.portal_moment(current) < data["valid_until"])

    return _ewb_step(bill, Operation.EXTEND_EWB, provider, check,
                     lambda request: provider.extend_eway_bill(request["ewbNo"], _portal_only(request)), keep, done)


def update_vehicle(bill, **given):
    """Part B through the GSP: the vehicle the goods now move on, from where and why."""
    provider = _provider()

    def check(held):
        return held.vehicle_request(now=timezone.now(), **given)

    def keep(held, request, data, exchange):
        held.keep_vehicle(request, data.get("updated_at") or exchange.sent_at, data.get("valid_until"), exchange)

    return _ewb_step(bill, Operation.UPDATE_VEHICLE, provider, check,
                     lambda request: provider.update_vehicle(request["ewbNo"], _portal_only(request)), keep,
                     lambda request, data: (data.get("vehicle_number") or "") == request["vehicleNo"])


def _portal_only(request):
    """The request as the portal takes it: what is kept beside it for this system (keys from "_") left out."""
    return {key: value for key, value in request.items() if not key.startswith("_") and key != "ewbNo"}
