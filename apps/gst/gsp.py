"""
The GSP adapter: one interface to the e-invoice portal (IRP) and the e-way
bill portal, through whichever GST Suvidha Provider the plant contracts.

    generate_irn(payload)                  register an invoice: its IRN
    cancel_irn(irn, reason, remarks)       cancel it, within 24 hours
    irn_by_document(type, number, date)    what the portal holds for a document
    generate_eway_bill(payload)            an e-way bill's number and validity
    cancel_eway_bill(number, reason, remarks)
    extend_eway_bill(number, request)      a new validity, near its expiry
    update_vehicle(number, request)        Part B: the vehicle it now moves on
    eway_bill_by_document(type, number, date)

Each answers an `Answer`: accepted, refused (with the portal's error codes
and words), found or not found. A call whose answer never came raises
`PortalTimeout`: the portal may have acted all the same, so nothing that
calls it ever takes a timeout for "not done" (portal.py asks by the
document before it generates again).

**Which provider.** Settings first (`GSP = {"provider": ..., ...}`), then
the environment (`ERP_GSP_PROVIDER`, `ERP_GSP_BASE_URL`,
`ERP_GSP_USERNAME`, `ERP_GSP_PASSWORD`, `ERP_GSP_CLIENT_ID`,
`ERP_GSP_CLIENT_SECRET`, `ERP_GSP_GSTIN`, `ERP_GSP_TIMEOUT`). Nothing is
read from a row: credentials are never stored in the database, and never
in what is kept of an exchange (scrub()), so neither a backup nor the
screen nor a log line carries them. With no provider named the adapter is
not set up and the documents go by hand, as before.

- "fake": `FakeProvider`, the portal's behaviour in memory, for tests and
  rehearsals. Refused where `PRODUCTION` is set.
- "nic_json": `NicJsonProvider`, the NIC request and response shapes over
  HTTPS through a GSP that passes them on as plain JSON, authenticated by
  headers. The paths, header names and the codes that mean "not found"
  and "duplicate" are settings: GSPs differ, and these are NOT CONFIRMED
  against any GSP's documentation (listed in the report).
"""

import base64
import datetime
import hashlib
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

ACCEPTED, REFUSED, FOUND, NOT_FOUND = "accepted", "refused", "found", "not_found"
# The portal's codes for "that document is registered already": generating again asks by document instead.
DUPLICATE_IRN_CODES = ("2150",)
DUPLICATE_EWB_CODES = ("604",)
SETTINGS_KEYS = ("provider", "base_url", "username", "password", "client_id", "client_secret", "gstin", "timeout")
SECRET_KEYS = ("password", "client_secret", "client_id")
# Keys never kept from a request or a response, whatever their value: a GSP that echoes a token keeps it out.
CREDENTIAL_NAMES = ("password", "secret", "token", "authtoken", "auth_token", "sek", "appkey", "app_key",
                    "client_id", "clientid", "username", "user_name")
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class PortalTimeout(Exception):
    """No answer came: the portal may or may not have acted."""


@dataclass
class Answer:
    outcome: str
    data: dict = field(default_factory=dict)
    codes: list = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    def words(self):
        """The portal's refusal in its own words, each with its code."""
        return "; ".join(f"{row.get('message') or 'no reason given'} (code {row.get('code') or '?'})"
                         for row in self.codes)

    def has_code(self, codes):
        return any(str(row.get("code")) in codes for row in self.codes)


def configuration():
    """What the adapter is set up with: settings.GSP, then ERP_GSP_* in the environment. Never a row."""
    given = dict(getattr(settings, "GSP", None) or {})
    found = {}
    for key in SETTINGS_KEYS:
        value = given.get(key)
        if value in (None, ""):
            value = os.environ.get(f"ERP_GSP_{key.upper()}", "")
        found[key] = value
    for key, value in given.items():
        found.setdefault(key, value)
    return found


def scrub(value, secrets=None):
    """`value` with every credential taken out: keys that name one dropped, any secret's text blanked."""
    secrets = [text for text in (secrets if secrets is not None else _secrets()) if text]
    if isinstance(value, dict):
        return {key: scrub(item, secrets) for key, item in value.items()
                if str(key).lower().replace("-", "_") not in CREDENTIAL_NAMES}
    if isinstance(value, list):
        return [scrub(item, secrets) for item in value]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[withheld]")
        return value
    return value


def _secrets():
    config = configuration()
    return [str(config.get(key) or "") for key in SECRET_KEYS]


def provider():
    """The provider the settings name, or None where the adapter is not set up (the documents go by hand)."""
    config = configuration()
    name = str(config.get("provider") or "").strip().lower()
    if not name:
        return None
    if name == "fake":
        if getattr(settings, "PRODUCTION", False):
            raise ValidationError("The GSP is set to the fake portal, which never runs in production: name the "
                                  "plant's GSP in the settings, or leave it empty and register by hand.")
        return FakeProvider()
    if name == "nic_json":
        return NicJsonProvider(config)
    raise ValidationError(f"The GSP is set to {name!r}, which this system does not know: it takes \"nic_json\", "
                          "or none (by hand).")


def provider_name():
    """The provider set up, in words for the screen, or "" (by hand). Says nothing of its credentials."""
    name = str(configuration().get("provider") or "").strip().lower()
    return {"fake": "The fake portal (tests and rehearsals)", "nic_json": "The GSP (NIC JSON)"}.get(name, name)


class Provider:
    """The interface. A provider answers an Answer or raises PortalTimeout; it keeps nothing itself."""

    name = ""

    def generate_irn(self, payload):
        raise NotImplementedError

    def cancel_irn(self, irn, reason, remarks):
        raise NotImplementedError

    def irn_by_document(self, doc_type, doc_number, doc_date):
        raise NotImplementedError

    def generate_eway_bill(self, payload):
        raise NotImplementedError

    def cancel_eway_bill(self, number, reason, remarks):
        raise NotImplementedError

    def extend_eway_bill(self, number, request):
        raise NotImplementedError

    def update_vehicle(self, number, request):
        raise NotImplementedError

    def eway_bill_by_document(self, doc_type, doc_number, doc_date):
        raise NotImplementedError


# -- The fake portal ---------------------------------------------------------------------------------------------

def financial_year(day):
    """2026-27 for any day from 1 April 2026 to 31 March 2027: part of what the IRN is the hash of."""
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def irn_of(gstin, day, doc_type, doc_number):
    """The IRN the portal makes: SHA-256 of the seller's GSTIN, the financial year, the type and the number."""
    return hashlib.sha256(f"{gstin}{financial_year(day)}{doc_type}{doc_number}".encode()).hexdigest()


def signed_qr(claims):
    """A QR in the portal's shape, a JWT whose body's `data` is the claims: the signature here is no signature."""
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return ".".join((part({"alg": "none", "typ": "JWT"}), part({"data": json.dumps(claims), "iss": "NIC (fake)"}),
                     "fake-signature"))


def days_valid(distance_km, over_dimensional=False):
    """Rule 138(10): a day for each 200 km or part (20 km for over-dimensional cargo)."""
    per = 20 if over_dimensional else 200
    distance = max(int(distance_km or 0), 1)
    return -(-distance // per)


def valid_until(start, days):
    """The day's end `days` days after `start`'s day, at the plant: a day ends at midnight (Rule 138(10))."""
    day = timezone.localtime(start).date() + datetime.timedelta(days=days)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(23, 59, 59)))


def _parse_day(text):
    return datetime.datetime.strptime(text, "%d/%m/%Y").date()


class FakePortal:
    """What the fake provider's portal holds, between calls of one test. reset() starts it empty."""

    PORTAL_DISTANCE_KM = 100  # what it works out from two PINs when told 0

    def __init__(self):
        self.reset()

    def reset(self):
        self.irns = {}          # (gstin, doc type, number, financial year) -> what it registered
        self.eway_bills = {}    # number -> what it generated
        self.script = {}        # operation -> reactions still to come, in order
        self.calls = []         # (operation, request)
        self.acks = 112610000000000
        self.numbers = 181000000000
        self.now = None         # a moment to answer at, or None for the clock

    def will(self, operation, *reactions):
        """The next calls of `operation` react so: "timeout", "accept_then_timeout", ("refuse", [(code, words)])."""
        self.script.setdefault(operation, []).extend(reactions)

    def clock(self):
        return self.now or timezone.now()

    def react(self, operation, request, act):
        self.calls.append((operation, json.loads(json.dumps(request, default=str))))
        reaction = self.script.get(operation, []).pop(0) if self.script.get(operation) else "accept"
        if reaction == "timeout":
            raise PortalTimeout(f"{operation}: no answer")
        if isinstance(reaction, tuple) and reaction[0] == "refuse":
            return Answer(REFUSED, codes=[{"code": str(code), "message": words} for code, words in reaction[1]],
                          raw={"Status": 0, "ErrorDetails": [{"ErrorCode": str(code), "ErrorMessage": words}
                                                             for code, words in reaction[1]]})
        answer = act()
        if reaction == "accept_then_timeout":
            raise PortalTimeout(f"{operation}: acted, and the answer was lost")
        return answer

    def made(self, operation):
        return [request for name, request in self.calls if name == operation]


FAKE_PORTAL = FakePortal()


def _refused(*rows):
    return Answer(REFUSED, codes=[{"code": code, "message": words} for code, words in rows],
                  raw={"Status": 0, "ErrorDetails": [{"ErrorCode": code, "ErrorMessage": words} for code, words in rows]})


class FakeProvider(Provider):
    """The portal's rules that matter here, in memory: one IRN a document, 24 hours to cancel, Rule 138(10)."""

    name = "fake"

    def __init__(self, portal=None):
        self.portal = portal or FAKE_PORTAL

    # The IRP

    def _irn_answer(self, held, outcome=ACCEPTED):
        data = {"irn": held["irn"], "ack_number": held["ack_number"], "ack_date": held["ack_date"],
                "signed_qr": held["signed_qr"], "status": held["status"], "cancelled_at": held.get("cancelled_at")}
        raw = {"Status": 1, "Data": {"Irn": held["irn"], "AckNo": int(held["ack_number"]),
                                     "AckDt": timezone.localtime(held["ack_date"]).strftime("%Y-%m-%d %H:%M:%S"),
                                     "SignedQRCode": held["signed_qr"], "Status": held["status"]}}
        return Answer(outcome, data=data, raw=raw)

    def generate_irn(self, payload):
        portal = self.portal

        def act():
            doc = payload["DocDtls"]
            day = _parse_day(doc["Dt"])
            gstin = payload["SellerDtls"]["Gstin"]
            key = (gstin, doc["Typ"], doc["No"], financial_year(day))
            if key in portal.irns:
                return _refused(("2150", "Duplicate IRN"))
            irn = irn_of(gstin, day, doc["Typ"], doc["No"])
            portal.acks += 1
            moment = portal.clock()
            held = {"irn": irn, "ack_number": str(portal.acks), "ack_date": moment, "status": "ACT", "signed_qr": signed_qr({
                "SellerGstin": gstin, "BuyerGstin": payload["BuyerDtls"]["Gstin"], "DocNo": doc["No"],
                "DocTyp": doc["Typ"], "DocDt": doc["Dt"], "TotInvVal": payload["ValDtls"]["TotInvVal"],
                "ItemCnt": len(payload.get("ItemList", [])), "Irn": irn,
                "IrnDt": timezone.localtime(moment).strftime("%Y-%m-%d %H:%M:%S")})}
            portal.irns[key] = held
            return self._irn_answer(held)

        return portal.react("generate_irn", payload, act)

    def cancel_irn(self, irn, reason, remarks):
        portal = self.portal

        def act():
            held = next((row for row in portal.irns.values() if row["irn"] == irn), None)
            if held is None:
                return _refused(("2154", "IRN is not found"))
            if held["status"] == "CNL":
                return _refused(("9999", "Invoice is already cancelled"))
            moment = portal.clock()
            if moment - held["ack_date"] > datetime.timedelta(hours=24):
                return _refused(("2270", "The allowed cancellation time limit is crossed, you cannot cancel the IRN"))
            held["status"], held["cancelled_at"] = "CNL", moment
            return Answer(ACCEPTED, data={"irn": irn, "cancelled_at": moment},
                          raw={"Status": 1, "Data": {"Irn": irn, "CancelDate": timezone.localtime(moment).strftime(
                              "%Y-%m-%d %H:%M:%S")}})

        return portal.react("cancel_irn", {"Irn": irn, "CnlRsn": reason, "CnlRem": remarks}, act)

    def irn_by_document(self, doc_type, doc_number, doc_date):
        portal = self.portal

        def act():
            held = next((row for (gstin, kind, number, year), row in portal.irns.items()
                         if kind == doc_type and number == doc_number and year == financial_year(doc_date)), None)
            if held is None:
                return Answer(NOT_FOUND, codes=[{"code": "2283", "message": "IRN details are not found"}],
                              raw={"Status": 0, "ErrorDetails": [{"ErrorCode": "2283",
                                                                  "ErrorMessage": "IRN details are not found"}]})
            return self._irn_answer(held, FOUND)

        return portal.react("irn_by_document", {"doctype": doc_type, "docnum": doc_number,
                                                "docdate": doc_date.strftime("%d/%m/%Y")}, act)

    # The e-way bill portal

    def _ewb_answer(self, held, outcome=ACCEPTED):
        data = {"number": held["number"], "generated_at": held["generated_at"], "valid_until": held["valid_until"],
                "status": held["status"], "vehicle_number": held["vehicle_number"],
                "cancelled_at": held.get("cancelled_at"), "updated_at": held.get("updated_at")}
        raw = {"ewayBillNo": int(held["number"]),
               "ewayBillDate": timezone.localtime(held["generated_at"]).strftime("%d/%m/%Y %I:%M:%S %p"),
               "validUpto": (timezone.localtime(held["valid_until"]).strftime("%d/%m/%Y %I:%M:%S %p")
                             if held["valid_until"] else None), "status": held["status"]}
        return Answer(outcome, data=data, raw=raw)

    def generate_eway_bill(self, payload):
        portal = self.portal

        def act():
            key = (payload["fromGstin"], payload["docType"], payload["docNo"])
            if any(row["key"] == key and row["status"] == "ACT" for row in portal.eway_bills.values()):
                return _refused(("604", "E-way bill(s) are already generated for the same document number, you "
                                        "cannot generate again on same document number"))
            portal.numbers += 1
            moment = portal.clock()
            vehicle = payload.get("vehicleNo") or ""
            moving = bool(vehicle or payload.get("transDocNo"))
            distance = int(payload.get("transDistance") or 0) or portal.PORTAL_DISTANCE_KM
            until = (valid_until(moment, days_valid(distance, payload.get("vehicleType") == "O"))
                     if moving else None)
            held = {"key": key, "number": str(portal.numbers), "generated_at": moment, "valid_until": until,
                    "status": "ACT", "vehicle_number": vehicle, "distance": distance}
            portal.eway_bills[held["number"]] = held
            return self._ewb_answer(held)

        return portal.react("generate_eway_bill", payload, act)

    def cancel_eway_bill(self, number, reason, remarks):
        portal = self.portal

        def act():
            held = portal.eway_bills.get(str(number))
            if held is None:
                return _refused(("325", "Could not retrieve data"))
            if held["status"] == "CNL":
                return _refused(("312", "This eway bill is either not generated by you or cancelled"))
            moment = portal.clock()
            if moment - held["generated_at"] > datetime.timedelta(hours=24):
                return _refused(("315", "Validity period lapsed, you cannot cancel this eway bill"))
            held["status"], held["cancelled_at"] = "CNL", moment
            return Answer(ACCEPTED, data={"number": held["number"], "cancelled_at": moment},
                          raw={"ewayBillNo": int(number),
                               "cancelDate": timezone.localtime(moment).strftime("%d/%m/%Y %I:%M:%S %p")})

        return portal.react("cancel_eway_bill", {"ewbNo": int(number), "cancelRsnCode": int(reason),
                                                 "cancelRmrk": remarks}, act)

    def extend_eway_bill(self, number, request):
        portal = self.portal

        def act():
            held = portal.eway_bills.get(str(number))
            if held is None or held["status"] != "ACT":
                return _refused(("325", "Could not retrieve data"))
            moment = portal.clock()
            if held["valid_until"] is None or abs(moment - held["valid_until"]) > datetime.timedelta(hours=8):
                return _refused(("383", "You can extend the validity only 8 hours before or after its expiry"))
            held["valid_until"] = valid_until(moment, days_valid(request.get("remainingDistance")))
            held["vehicle_number"] = request.get("vehicleNo") or held["vehicle_number"]
            held["updated_at"] = moment
            return self._ewb_answer(held)

        return portal.react("extend_eway_bill", dict(request, ewbNo=int(number)), act)

    def update_vehicle(self, number, request):
        portal = self.portal

        def act():
            held = portal.eway_bills.get(str(number))
            if held is None or held["status"] != "ACT":
                return _refused(("325", "Could not retrieve data"))
            moment = portal.clock()
            if held["valid_until"] is not None and moment > held["valid_until"]:
                return _refused(("358", "The validity of this e-way bill has expired; extend it first"))
            if held["valid_until"] is None:
                held["valid_until"] = valid_until(moment, days_valid(held["distance"]))
            held["vehicle_number"], held["updated_at"] = request["vehicleNo"], moment
            return self._ewb_answer(held)

        return portal.react("update_vehicle", dict(request, ewbNo=int(number)), act)

    def eway_bill_by_document(self, doc_type, doc_number, doc_date):
        portal = self.portal

        def act():
            held = next((row for row in sorted(portal.eway_bills.values(), key=lambda row: row["generated_at"],
                                               reverse=True)
                         if row["key"][1:] == (doc_type, doc_number)), None)
            if held is None:
                return Answer(NOT_FOUND, codes=[{"code": "325", "message": "Could not retrieve data"}],
                              raw={"error": {"errorCodes": "325"}})
            return self._ewb_answer(held, FOUND)

        return portal.react("eway_bill_by_document", {"docType": doc_type, "docNo": doc_number,
                                                      "docDate": doc_date.strftime("%d/%m/%Y")}, act)


# -- NIC shapes through a GSP ------------------------------------------------------------------------------------

class NicJsonProvider(Provider):
    """
    The NIC request and response shapes, through a GSP that passes them as plain JSON over HTTPS with the
    credentials in headers. `transport(method, url, headers, body, timeout)` returns (status, text); by default
    urllib's, replaced in tests. What it keeps is only the request body and the response, scrubbed.
    """

    name = "nic_json"
    PATHS = {
        "generate_irn": ("POST", "/eicore/v1.03/Invoice"),
        "cancel_irn": ("POST", "/eicore/v1.03/Invoice/Cancel"),
        "irn_by_document": ("GET", "/eicore/v1.03/Invoice/irnbydocdetails?doctype={doc_type}&docnum={doc_number}"
                                   "&docdate={doc_date}"),
        "generate_eway_bill": ("POST", "/ewaybillapi/v1.03/ewayapi?action=GENEWAYBILL"),
        "cancel_eway_bill": ("POST", "/ewaybillapi/v1.03/ewayapi?action=CANEWB"),
        "extend_eway_bill": ("POST", "/ewaybillapi/v1.03/ewayapi?action=EXTENDVALIDITY"),
        "update_vehicle": ("POST", "/ewaybillapi/v1.03/ewayapi?action=VEHEWB"),
        "eway_bill_by_document": ("GET", "/ewaybillapi/v1.03/ewayapi/GetEwayBillGeneratedByConsigner?docType="
                                         "{doc_type}&docNo={doc_number}"),
    }
    HEADERS = {"username": "user_name", "password": "password", "client_id": "client_id",
               "client_secret": "client_secret", "gstin": "gstin"}
    NOT_FOUND_CODES = ("2283", "325")

    def __init__(self, config, transport=None):
        self.config = config
        self.base_url = str(config.get("base_url") or "").rstrip("/")
        if not self.base_url.startswith("https://"):
            raise ValidationError("The GSP's address must be https://: credentials go with every call.")
        self.timeout = float(config.get("timeout") or 30)
        self.paths = dict(self.PATHS, **(config.get("paths") or {}))
        self.headers = dict(self.HEADERS, **(config.get("headers") or {}))
        self.not_found = tuple(str(code) for code in (config.get("not_found_codes") or self.NOT_FOUND_CODES))
        self.transport = transport or _urllib_transport

    def _call(self, operation, body=None, **where):
        method, path = self.paths[operation]
        url = self.base_url + path.format(**{key: urllib.parse.quote(str(value)) for key, value in where.items()})
        headers = {"Content-Type": "application/json"}
        for key, header in self.headers.items():
            if self.config.get(key):
                headers[header] = str(self.config[key])
        try:
            status, text = self.transport(method, url, headers, json.dumps(body) if body is not None else None,
                                          self.timeout)
        except (socket.timeout, TimeoutError, urllib.error.URLError, ConnectionError) as exc:
            raise PortalTimeout(f"{operation}: {exc.__class__.__name__}") from None
        if status >= 500:
            # The GSP's own trouble: whether the portal acted is not known.
            raise PortalTimeout(f"{operation}: the GSP answered {status}")
        try:
            answer = json.loads(text or "{}")
        except ValueError:
            raise PortalTimeout(f"{operation}: an answer that is not JSON") from None
        return scrub(answer if isinstance(answer, dict) else {"answer": answer}, self._secrets())

    def _secrets(self):
        return [str(self.config.get(key) or "") for key in SECRET_KEYS]

    @staticmethod
    def _codes(answer):
        rows = answer.get("ErrorDetails") or answer.get("errorDetails") or []
        codes = [{"code": str(row.get("ErrorCode") or row.get("errorCode") or ""),
                  "message": str(row.get("ErrorMessage") or row.get("errorMessage") or "")} for row in rows]
        error = answer.get("error")
        if not codes and isinstance(error, dict):
            for code in str(error.get("errorCodes") or "").strip(",").split(","):
                if code.strip():
                    codes.append({"code": code.strip(), "message": str(error.get("message") or "")})
        if not codes and answer.get("message"):
            codes.append({"code": "", "message": str(answer["message"])})
        return codes

    @staticmethod
    def _ok(answer):
        return str(answer.get("Status", answer.get("status", ""))) in ("1", "ACT") or bool(answer.get("Data")) \
            or bool(answer.get("data")) or "ewayBillNo" in answer

    def _irn(self, answer, outcome):
        data = answer.get("Data") or answer.get("data") or {}
        if isinstance(data, str):
            data = json.loads(data)
        return Answer(outcome, raw=answer, data={
            "irn": data.get("Irn", ""), "ack_number": str(data.get("AckNo", "")),
            "ack_date": portal_moment(data.get("AckDt")), "signed_qr": data.get("SignedQRCode", ""),
            "status": data.get("Status", "ACT"), "cancelled_at": portal_moment(data.get("CancelDate"))})

    def _ewb(self, answer, outcome):
        data = answer.get("data") if isinstance(answer.get("data"), dict) else answer
        return Answer(outcome, raw=answer, data={
            "number": str(data.get("ewayBillNo") or data.get("ewbNo") or ""),
            "generated_at": portal_moment(data.get("ewayBillDate") or data.get("ewbDate")),
            "valid_until": portal_moment(data.get("validUpto")), "status": data.get("status", "ACT"),
            "vehicle_number": data.get("vehicleNo", ""), "cancelled_at": portal_moment(data.get("cancelDate")),
            "updated_at": portal_moment(data.get("vehUpdDate") or data.get("updatedDate"))})

    def _refused_or(self, answer, read, found=False):
        if self._ok(answer):
            return read(answer, FOUND if found else ACCEPTED)
        codes = self._codes(answer)
        if found and any(row["code"] in self.not_found for row in codes):
            return Answer(NOT_FOUND, codes=codes, raw=answer)
        return Answer(REFUSED, codes=codes, raw=answer)

    def generate_irn(self, payload):
        return self._refused_or(self._call("generate_irn", payload), self._irn)

    def cancel_irn(self, irn, reason, remarks):
        answer = self._call("cancel_irn", {"Irn": irn, "CnlRsn": reason, "CnlRem": remarks})
        return self._refused_or(answer, lambda raw, outcome: Answer(outcome, raw=raw, data={
            "irn": (raw.get("Data") or {}).get("Irn", irn),
            "cancelled_at": portal_moment((raw.get("Data") or {}).get("CancelDate"))}))

    def irn_by_document(self, doc_type, doc_number, doc_date):
        return self._refused_or(self._call("irn_by_document", doc_type=doc_type, doc_number=doc_number,
                                           doc_date=doc_date.strftime("%d/%m/%Y")), self._irn, found=True)

    def generate_eway_bill(self, payload):
        return self._refused_or(self._call("generate_eway_bill", payload), self._ewb)

    def cancel_eway_bill(self, number, reason, remarks):
        return self._refused_or(self._call("cancel_eway_bill", {"ewbNo": int(number), "cancelRsnCode": int(reason),
                                                                "cancelRmrk": remarks}), self._ewb)

    def extend_eway_bill(self, number, request):
        return self._refused_or(self._call("extend_eway_bill", dict(request, ewbNo=int(number))), self._ewb)

    def update_vehicle(self, number, request):
        return self._refused_or(self._call("update_vehicle", dict(request, ewbNo=int(number))), self._ewb)

    def eway_bill_by_document(self, doc_type, doc_number, doc_date):
        return self._refused_or(self._call("eway_bill_by_document", doc_type=doc_type, doc_number=doc_number),
                                self._ewb, found=True)


def _urllib_transport(method, url, headers, body, timeout):
    request = urllib.request.Request(url, data=body.encode() if body is not None else None, headers=headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as refused:
        return refused.code, refused.read().decode()


def portal_moment(text):
    """A time the portal stamps, in India's time ("2026-09-10 11:30:00", "10/09/2026 11:30:00 AM"), made aware."""
    if text in (None, ""):
        return None
    if isinstance(text, datetime.datetime):
        return text if timezone.is_aware(text) else text.replace(tzinfo=IST)
    try:
        moment = datetime.datetime.fromisoformat(str(text))
        return moment if timezone.is_aware(moment) else moment.replace(tzinfo=IST)
    except ValueError:
        pass
    for shape in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.datetime.strptime(str(text), shape).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def kept(value):
    """`value` as it can be kept in a JSON column: moments and amounts as text, credentials scrubbed."""
    return scrub(json.loads(json.dumps(value, default=lambda item: item.isoformat()
                                       if isinstance(item, (datetime.date, datetime.datetime)) else str(item))))

