"""
A run that mails many asks once whether mail is set up, and hands back each mail the server would not take
(apps.core.mail: refuse_unless_set_up, sent_or_why; O673). One mail sent alone is refused in the same words
(deliver; O675).
"""

import smtplib

from django.core.exceptions import ValidationError
from django.core.mail.backends.locmem import EmailBackend as LocMem
from django.test import SimpleTestCase, TestCase, override_settings

from .history import RecordEvent
from .mail import NOT_SET_UP, deliver, refuse_unless_set_up, sent_or_why
from .models import Party

# The addresses RefusingBackend's server does not know: a customer's and a login's.
REFUSED = frozenset({"ap@b.example", "b_controller@example.com"})


class RefusingBackend(LocMem):
    """A mail server that refuses an address it does not know at RCPT, as smtplib reports it, and takes the rest."""

    def send_messages(self, messages):
        for message in messages:
            refused = [address for address in message.recipients() if address in REFUSED]
            if refused:
                raise smtplib.SMTPRecipientsRefused({address: (550, b"5.1.1 User unknown") for address in refused})
        return super().send_messages(messages)


class SentOrWhyTests(SimpleTestCase):
    def raising(self, error):
        def send():
            raise error
        return send

    def test_a_mail_that_went_says_nothing(self):
        self.assertEqual(sent_or_why(lambda: 1), "")

    def test_each_refusal_says_what_the_server_said(self):
        cases = [
            (smtplib.SMTPRecipientsRefused({"ap@b.example": (550, b"5.1.1 User unknown")}),
             "The mail server refused ap@b.example: 550 5.1.1 User unknown."),
            (smtplib.SMTPDataError(554, b"Message rejected: Email address is not verified."),
             "The mail server refused it: 554 Message rejected: Email address is not verified."),
            (ConnectionRefusedError(111, "Connection refused"),
             "The connection to the mail server failed: [Errno 111] Connection refused."),
            (ValueError('Invalid address "ap@"'), 'The mail could not be written: Invalid address "ap@".'),
            (OSError(), "The connection to the mail server failed: OSError."),
        ]
        for error, said in cases:
            with self.subTest(type(error).__name__):
                self.assertEqual(sent_or_why(self.raising(error)), said)

    def test_a_fault_that_is_not_the_mail_s_is_raised(self):
        with self.assertRaises(TypeError):
            sent_or_why(self.raising(TypeError("not the mail")))


class RefuseUnlessSetUpTests(SimpleTestCase):
    @override_settings(EMAIL_BACKEND="apps.core.mail.NotConfiguredBackend")
    def test_with_no_mail_server_it_is_refused_once_in_a_sentence(self):
        with self.assertRaisesMessage(ValidationError, NOT_SET_UP):
            refuse_unless_set_up()

    @override_settings(EMAIL_BACKEND="apps.core.tests_mail.RefusingBackend")
    def test_with_one_it_is_not(self):
        self.assertIsNone(refuse_unless_set_up())


@override_settings(EMAIL_BACKEND="apps.core.tests_mail.RefusingBackend")
class DeliverTests(TestCase):
    """
    One mail sent alone, every document's Send: an address the server refused answered a server error with an error
    id, the clerk with nothing to mend it by (O675). Now refused in what the server said, nothing written as sent.
    """

    def setUp(self):
        self.party = Party.objects.create(code="C-B", name="B Traders")

    def mails(self):
        return list(RecordEvent.objects.filter(object_id=self.party.pk, kind="mail").values_list("summary", flat=True))

    def test_an_address_the_server_refuses_is_refused_in_its_words_and_nothing_is_written(self):
        with self.assertRaises(ValidationError) as refused:
            deliver(self.party, "ap@b.example", "Statement", "Dear B Traders", what="Note")
        self.assertEqual(refused.exception.messages, ["The mail server refused ap@b.example: 550 5.1.1 User unknown."])
        self.assertEqual(self.mails(), [])

    def test_one_it_takes_is_written(self):
        self.assertEqual(deliver(self.party, "ap@a.example", "Statement", "Dear B Traders", what="Note"),
                         "ap@a.example")
        self.assertEqual(self.mails(), ["Note to ap@a.example"])
