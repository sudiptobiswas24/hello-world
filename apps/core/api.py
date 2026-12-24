"""
Turning a model's refusal into an answer the caller can read.

Every document in this codebase enforces its rules in `save()` — a
posted bill cannot be edited, a leaver cannot book next summer's
holiday, a movement must say which unit it counts in. Those raise
Django's ValidationError, which DRF does not know about, so an API
caller who broke a rule got a 500 and a stack trace instead of a 400
and the sentence the model wrote for them.

One handler rather than a try/except at every write, because the rules
live in save() and there is no list of the places that call it.
"""

import datetime
import logging
import re
from decimal import Decimal

from django.apps import apps as django_apps
from django.core.exceptions import FieldDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import (
    CheckConstraint,
    ProtectedError,
    Q,
    RestrictedError,
    UniqueConstraint,
)
from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail, ParseError
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import BaseFilterBackend, OrderingFilter, SearchFilter
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from apps.core.models import to_date

logger = logging.getLogger(__name__)


def exception_handler(exc, context):
    """
    Map a model-level refusal onto the DRF error it always meant. A
    refusal about one field stays about that field, so a form can show it
    beside the box; the rest is a list of sentences.
    """
    from .approvals import PolicyRefusal

    if isinstance(exc, PolicyRefusal):
        # Told in full only to whoever may see what it weighs (O299).
        request = context.get("request")
        exc = DjangoValidationError(exc.told_to(getattr(request, "user", None)))
    if isinstance(exc, DjangoValidationError):
        if hasattr(exc, "error_dict"):
            exc = DRFValidationError({
                ("non_field_errors" if field == "__all__" else field): messages
                for field, messages in exc.message_dict.items()
            })
        else:
            exc = DRFValidationError(exc.messages if hasattr(exc, "messages") else [str(exc)])
    elif isinstance(exc, (ProtectedError, RestrictedError)):
        # Deleting what other records still point at: a customer with
        # invoices, a warehouse with stock movements.
        users = sorted({f"{type(row)._meta.verbose_name_plural}" for row in exc.protected_objects
                        } if isinstance(exc, ProtectedError) else {
                        f"{type(row)._meta.verbose_name_plural}" for row in exc.restricted_objects})
        exc = DRFValidationError({"non_field_errors": [
            f"Still used by {', '.join(users) or 'other records'}, so it cannot be deleted. "
            "Archive it instead, where it can be archived."]})
    elif isinstance(exc, IntegrityError):
        # A rule the database holds that nothing in Python asked first: a
        # serializer never runs check constraints. Refused in words, beside
        # the field where the rule is about one, rather than a 500. Logged,
        # because a posting of our own breaking one is a bug to find.
        logger.warning("The database refused a write: %s", exc)
        exc = DRFValidationError(refused_by_database(exc))
    if isinstance(exc, DRFValidationError):
        exc.detail = in_plain_words(exc.detail, context)
    return drf_exception_handler(exc, context)


# DRF's own refusals, written for a programmer ("This field may not be null.", "The fields employee, on must make a
# unique set.", "hh:mm[:ss[.uuuuuu]]"), reached the clerk beside the box and in the toast (inv6, gst6, hr6, hr1).
# Each is said again in words; a sentence of the codebase's own is left as it is. The form puts its own label before
# each (api/client.ts), so none names its field.
EMPTY = "This cannot be left empty."
PLAIN_WORDS = [
    (re.compile(r"This field may not be null\.|This field is required\.|This field may not be blank\."), lambda m: EMPTY),
    (re.compile(r"This list may not be empty\."), lambda m: "Add at least one."),
    (re.compile(r"Time has wrong format\. .*"), lambda m: "Write a time as hours and minutes, like 09:30."),
    (re.compile(r"Date has wrong format\. .*"), lambda m: "Write a date as year, month and day, like 2026-12-24."),
    (re.compile(r"Datetime has wrong format\. .*"), lambda m: "Write a date and a time, like 2026-12-24 09:30."),
    (re.compile(r"A valid number is required\."), lambda m: "Write a number, like 12.50."),
    (re.compile(r"A valid integer is required\."), lambda m: "Write a whole number."),
    (re.compile(r"Must be a valid boolean\."), lambda m: "Answer yes or no."),
    (re.compile(r"Ensure that there are no more than (\d+) decimal places\."),
     lambda m: f"Write at most {m[1]} places after the point."),
    (re.compile(r"Ensure that there are no more than (\d+) digits in total\."),
     lambda m: f"That is too large: at most {m[1]} digits in all."),
    (re.compile(r"Ensure that there are no more than (\d+) digits before the decimal point\."),
     lambda m: f"That is too large: at most {m[1]} digits before the point."),
    (re.compile(r"Ensure this value is greater than or equal to (.+)\."), lambda m: f"It must be at least {m[1]}."),
    (re.compile(r"Ensure this value is less than or equal to (.+)\."), lambda m: f"It must be at most {m[1]}."),
    (re.compile(r"Ensure this field has no more than (\d+) characters\."),
     lambda m: f"Write at most {m[1]} characters."),
    (re.compile(r'"(.*)" is not a valid choice\.'), lambda m: f"{m[1] or 'That'} is not one of the choices."),
    (re.compile(r'Invalid pk "(.*)" - object does not exist\.'),
     lambda m: "No such record: it may have been deleted. Choose it again."),
    (re.compile(r"Incorrect type\. Expected pk value, received \w+\."), lambda m: "Choose one from the list."),
    (re.compile(r"(.+) with this (.+) already exists\."),
     lambda m: f"Another {_lower_first(m[1])} already has this {_lower_first(m[2])}."),
]
UNIQUE_SET = re.compile(r"The fields (.+) must make a unique set\.")


def _lower_first(words):
    """A name said mid-sentence: "Leave policy" as "leave policy", "GSTIN" as it is."""
    return words[:1].lower() + words[1:] if words[1:2].islower() else words


def in_plain_words(detail, context):
    """`detail` with each of DRF's own sentences said in words (PLAIN_WORDS); anything else as it was."""
    if isinstance(detail, dict):
        return {key: in_plain_words(value, context) for key, value in detail.items()}
    if isinstance(detail, list):
        return [in_plain_words(value, context) for value in detail]
    if not isinstance(detail, str):
        return detail
    code = getattr(detail, "code", None)
    together = UNIQUE_SET.fullmatch(detail)
    if together:
        return ErrorDetail(already_entered([name.strip() for name in together[1].split(",")], context), code=code)
    for pattern, words in PLAIN_WORDS:
        match = pattern.fullmatch(detail)
        if match:
            return ErrorDetail(words(match), code=code)
    return detail


def already_entered(names, context):
    """
    A second record of what may be entered once (an employee's day, an allowance for a year), told by what it was
    entered for: "Already entered for 304 - Ganesh More, 22 Dec 2026: open that one to change it." By the fields'
    names where what was sent cannot be read back.
    """
    view = context.get("view")
    request = context.get("request")
    try:
        model = view.get_queryset().model
    except Exception:  # noqa: BLE001 - a view with no queryset: said by the fields' names
        model = None
    data = getattr(request, "data", None)
    said = []
    for name in names:
        value = data.get(name) if hasattr(data, "get") else None
        told = _value_in_words(model, name, value) if model is not None and value not in (None, "") else None
        if told is None:
            labels = [(_label(model, one) if model is not None else one.replace("_", " ")) for one in names]
            both = ", ".join(labels[:-1]) + f" and {labels[-1]}" if len(labels) > 1 else labels[0]
            return f"Another record already has this {both}: open that one to change it."
        said.append(told)
    return f"Already entered for {', '.join(said)}: open that one to change it."


def _value_in_words(model, name, value):
    """What `value`, sent for `name`, names: the record it points at, a date as the screens write it, a choice's words."""
    try:
        field = model._meta.get_field(name)
    except FieldDoesNotExist:
        return None
    if field.is_relation and field.related_model is not None:
        try:
            found = field.related_model._default_manager.filter(pk=value).first()
        except (TypeError, ValueError, DjangoValidationError):
            return None
        return str(found) if found is not None else None
    if field.get_internal_type() == "DateField":
        try:
            day = datetime.date.fromisoformat(str(value))
        except ValueError:
            return None
        return day.strftime("%d %b %Y")
    if field.choices:
        return str(dict(field.flatchoices).get(value, value))
    return str(value)


COMPARISONS = {"gt": "more than", "gte": "at least", "lt": "less than", "lte": "at most"}


def _constraint(name):
    for model in django_apps.get_models():
        for constraint in model._meta.constraints:
            if constraint.name == name:
                return model, constraint
    return None, None


def _label(model, field_name):
    try:
        return str(model._meta.get_field(field_name).verbose_name)
    except FieldDoesNotExist:
        return field_name.replace("_", " ")


def refused_by_database(error):
    """{field: [sentence]} for a constraint the database enforced."""
    text = str(error)
    # PostgreSQL: Key (code)=(C-1) already exists. SQLite: UNIQUE
    # constraint failed: core_party.code.
    # Only a uniqueness rule is a duplicate: PostgreSQL writes "Key (x)=(y)"
    # under a foreign-key violation too, which read as "another record
    # already has this" for a record that does not exist at all.
    duplicate = "duplicate key" in text or "UNIQUE constraint failed" in text
    unique = duplicate and (re.search(r"Key \((\w+)(?:, [^)]*)?\)=", text) or re.search(
        r"UNIQUE constraint failed: \w+\.(\w+)", text))
    if "foreign key" in text.lower():
        return {"non_field_errors": ["Refused: it names a record that does not exist."]}
    if unique:
        field = unique.group(1)
        return {field: [f"Another record already has this {field.replace('_', ' ')}."]}
    named = re.search(r'constraint(?: failed)?:? "?(\w+)"?', text)
    model, constraint = _constraint(named.group(1)) if named else (None, None)
    if isinstance(constraint, CheckConstraint):
        check = getattr(constraint, "condition", None) or getattr(constraint, "check", None)
        if isinstance(check, Q) and not check.negated and len(check.children) == 1 \
                and isinstance(check.children[0], tuple):
            path, value = check.children[0]
            field, _, lookup = path.partition("__")
            if lookup in COMPARISONS and isinstance(value, (int, Decimal)):
                label = _label(model, field)
                return {field: [f"{label[:1].upper()}{label[1:]} must be {COMPARISONS[lookup]} {value}."]}
    if isinstance(constraint, UniqueConstraint):
        return {"non_field_errors": ["Another record already has these details."]}
    rule = named.group(1).replace("_", " ") if named else "a rule of the database"
    return {"non_field_errors": [f"Refused: that breaks {rule}."]}


def required(data, *names, message="This field is required."):
    """Refuse, beside each one, the fields in `names` the request left blank."""
    missing = [name for name in names if not data.get(name)]
    if missing:
        raise DRFValidationError({name: [message] for name in missing})


def takes_only(data, *names):
    """
    Refuse, beside each one, a key the request sent that a view reading its body by hand does not take (O574).

    A create that reads request.data itself, rather than through a serializer, reads the keys it knows and
    drops the rest without a word: a payment voucher sent a `date` was made, 201, and the date lost. Such
    a view names every key it reads here, before it reads one. Not the same as the shared ModelSerializer's rule
    (O565), which refuses only a read-only list sent to it and lets a record's other read-back fields be sent
    back: a body read by hand reads nothing back, so any key it does not name is one it would lose.
    """
    if not hasattr(data, "keys"):
        return
    unknown = sorted(set(data.keys()) - set(names))
    if unknown:
        taken = ", ".join(f"`{name}`" for name in names) or "nothing"
        raise DRFValidationError({key: [f"This does not take `{key}`, and would drop it without a word; it takes "
                                        f"{taken}."] for key in unknown})


def plain(value):
    """A quantity as people write it: 1000, not 1E+3 (normalize() alone) or 1000.0000; None stays None."""
    return None if value is None else format(Decimal(value).normalize(), "f")


def record_or_404(model, value, field, optional=False):
    """
    The `model` row a request names by id in `field`. An id that is not a
    number is refused beside the field; get_object_or_404 alone raised
    ValueError on "MAIN" or an account code, which was a 500. `optional`:
    None for a field left blank.
    """
    from rest_framework.generics import get_object_or_404

    if optional and value in (None, ""):
        return None
    try:
        pk = int(str(value).strip())
    except ValueError:
        raise DRFValidationError({field: [f"{value!r} is not the id of a {model._meta.verbose_name}."]}) from None
    return get_object_or_404(model, pk=pk)


def whole_number(data, name, default=None, least=0):
    """
    A count of days, weeks or lines from a request: `default` when not
    given, refused in words when it is not a whole number at least `least`.
    int() of what a form sent was a 500 on the first typo.
    """
    value = data.get(name)
    if value in (None, ""):
        return default
    try:
        number = int(str(value).strip())
    except ValueError:
        raise DRFValidationError({name: [f"{value!r} is not a whole number."]}) from None
    if number < least:
        raise DRFValidationError({name: [f"It must be at least {least}."]})
    return number


def quantities_by_line(requested, lines, document):
    """
    {"<line id>": "3"} from a request, as {line: Decimal}: part of a
    document to credit, debit or send back. None when nothing was asked,
    which means all of it.

    One reading for every correction that can be partial. Purchasing's
    debit note and goods return took none at all while the sales mirrors
    did, so a screen offering part sent back the whole.
    """
    from decimal import Decimal, InvalidOperation

    if not requested:
        return None
    if not isinstance(requested, dict):
        raise DRFValidationError({"quantities": ['Give them by line: {"<line id>": "3"}.']})
    by_id = {str(line.pk): line for line in lines}
    chosen = {}
    for line_id, quantity in requested.items():
        line = by_id.get(str(line_id))
        if line is None:
            raise DRFValidationError({"quantities": [f"Line {line_id} is not on this {document}."]})
        try:
            value = Decimal(str(quantity).strip())
        except (InvalidOperation, ValueError):
            value = None
        if value is None or not value.is_finite():
            raise DRFValidationError({"quantities": [f"{quantity!r} is not a quantity."]})
        chosen[line] = value
    return chosen


def money_amount(data, name):
    """
    An amount of money from a request, to the paisa: None when not given,
    refused beside the field when it is not a number above nothing or
    carries more places than money has.
    """
    from decimal import Decimal, InvalidOperation

    value = data.get(name)
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        amount = None
    if amount is None or not amount.is_finite():
        raise DRFValidationError({name: [f"{value!r} is not an amount."]})
    if amount <= 0:
        raise DRFValidationError({name: ["It must be above nothing."]})
    if amount != amount.quantize(Decimal("0.01")):
        raise DRFValidationError({name: ["Money has two places: give it to the paisa."]})
    return amount


class ObjectJSONParser(JSONParser):
    """
    Every JSON body as what each action reads it as: an object of named
    fields. The actions read their body with request.data.get, three
    hundred of them, and a list or a bare value posted to one answered
    500 (O191: AttributeError: 'list' object has no attribute 'get', on
    supplier_note and objection). Refused here, where every action reads
    its body, in words, before any of them asks; a body that is not JSON
    at all is refused by the parser itself (400, "JSON parse error").
    The default parser (settings.REST_FRAMEWORK); audit_invariants
    reports a view that reads its body past it.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        try:
            data = super().parse(stream, media_type, parser_context)
        except RecursionError:
            # json.load recurses once per bracket: "[" two hundred thousand times answered 500 (review F5).
            raise ParseError("The body nests deeper than any record's fields do: send the fields as an object.")
        if not isinstance(data, dict):
            raise ParseError(
                f"Send the fields as an object, {{\"name\": value}}, not {type(data).__name__ if data is not None else 'null'}.")
        return data


TRUE = {"true", "1", "yes", "on"}
FALSE = {"false", "0", "no", "off"}


def posts_its_notes(user, corrected):
    """
    Whether the notes a goods movement raises post, or wait as drafts: a customer return's credit
    notes, a return to vendor's debit notes. They post only for someone who may post the kind of
    document they correct (sales.post_invoice for an invoice, purchasing.post_bill for a bill);
    anyone else's wait, as drafts, for the AR or AP side to post. A store hand taking goods back
    moves stock, not a receivable (O292; purchasing's since review F8).
    """
    meta = corrected._meta
    return user.has_perm(f"{meta.app_label}.post_{meta.model_name}")


def flag(data, name, default):
    """
    A yes-or-no from a request, however it was said.

    bool("false") is True: a replacement posted from a form as
    credit_invoices=false credited the invoice anyway. A JSON boolean, or
    a word a form would send, or the default when absent; anything else is
    refused rather than guessed at.
    """
    value = data.get(name, default)
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in TRUE:
        return True
    if text in FALSE:
        return False
    raise DRFValidationError(f"{name} must be true or false, not {value!r}.")


REQUIRED = object()
POSITIVE, NOT_NEGATIVE, ANY_SIGN = "positive", "not negative", "any sign"


# A figure as a person or a screen writes it: ASCII digits, one point, an exponent at most; nothing around it.
NUMBER_TEXT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
WIDEST_COLUMN = 18  # max_digits of the widest decimal column in the schema (money and quantities)


def number(data, name, places=None, *, field=None, digits=WIDEST_COLUMN, sign=POSITIVE, default=REQUIRED):
    """
    A number from a request (its body or its query), as a Decimal, or a 400
    beside the field in words (O318).

    Decimal(str(...)) took "Infinity" and "NaN" as numbers, and each site
    that asked found its own way to fail: a 500 for proceeds of Infinity on
    an asset's disposal, a promised date for -5 metres. This refuses:
    - what is not a figure written in ASCII digits, with nothing around it
      (NaN, Infinity, `1_0`, Arabic-Indic digits, a figure in spaces);
    - a sign the field does not take (`sign`: POSITIVE, above nothing;
      NOT_NEGATIVE; ANY_SIGN);
    - more places than the column holds, and more digits before the point
      than it holds: the column is `field` (a model's DecimalField, whose
      decimal_places and max_digits are taken), or `places` and `digits`
      (its max_digits, the widest column's when not said). Proceeds of 17
      digits passed a fixed cap of 18 and failed at the database, a 500 on
      PostgreSQL, since a journal line holds 18 digits with 2 of them places
      (review_sechr F3). `places` None only where the model the figure goes
      to checks its own places, and says so.
    Absent or empty is `default` when one is given (None, or a figure), and
    refused when not. `audit_invariants` (numbers_read_around_the_reader)
    names any new Decimal made straight from a request.
    """
    from decimal import Decimal

    if field is not None:
        places, digits = field.decimal_places, field.max_digits
    value = data.get(name) if hasattr(data, "get") else None
    if value is None or (isinstance(value, str) and not value.strip()):
        if default is REQUIRED:
            raise DRFValidationError({name: ["Give it as a number."]})
        if default is None:
            return None
        value = default
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise DRFValidationError({name: [f"{value!r} is not a number."]})
    text = str(value)
    if not NUMBER_TEXT.fullmatch(text):
        raise DRFValidationError({name: [f"{value!r} is not a number."]})
    figure = Decimal(text)
    if sign == POSITIVE and figure <= 0:
        raise DRFValidationError({name: ["It must be above nothing."]})
    if sign == NOT_NEGATIVE and figure < 0:
        raise DRFValidationError({name: ["It cannot be below nothing."]})
    whole_digits = digits - (places or 0)
    if figure and figure.adjusted() >= whole_digits:
        raise DRFValidationError({name: [f"{value!r} is too large a figure: it holds {whole_digits} digits before "
                                         "the point at most."]})
    if figure.as_tuple().exponent > 0:
        figure = figure.quantize(Decimal(1))  # 1E+3 as 1000, as the API will show it
    if places is not None and figure != figure.quantize(Decimal(1).scaleb(-places)):
        raise DRFValidationError({name: [f"It holds {places} places at most." if places else "It is a whole number."]})
    return figure + 0


class HeaderPagination(PageNumberPagination):
    """
    Every list in pages, the body still a plain list.

    Nothing was paginated: with a year of a plant's data, the invoice,
    order and bill lists did not answer inside a minute and the journal
    entries came back as ten megabytes. Pages of 50 by default,
    `?page_size=` up to 500, `?page=` to move.

    The count and the neighbouring pages go in headers rather than an
    envelope, so a caller that read the list as a list still does:
    X-Total-Count, X-Page, X-Page-Size and a Link header with rel next
    and prev.
    """

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 500

    def paginate_queryset(self, queryset, request, view=None):
        # Pages of an unordered list can repeat or skip rows from one page
        # to the next; the key gives every list an order to page through.
        if hasattr(queryset, "ordered") and not queryset.ordered:
            queryset = queryset.order_by("pk")
        return super().paginate_queryset(queryset, request, view)

    def get_paginated_response(self, data):
        links = []
        if self.get_next_link():
            links.append(f'<{self.get_next_link()}>; rel="next"')
        if self.get_previous_link():
            links.append(f'<{self.get_previous_link()}>; rel="prev"')
        headers = {
            "X-Total-Count": str(self.page.paginator.count),
            "X-Page": str(self.page.number),
            "X-Page-Size": str(self.get_page_size(self.request)),
        }
        if links:
            headers["Link"] = ", ".join(links)
        return Response(data, headers=headers)

    def get_paginated_response_schema(self, schema):
        return schema


def _field_at(model, path):
    """The field a lookup path like `entry__posted` ends on."""
    *hops, last = path.split("__")
    for hop in hops:
        model = model._meta.get_field(hop).related_model
    return model._meta.get_field(last)


class FieldFilter(BaseFilterBackend):
    """
    `?customer=12&status=confirmed&from=2026-04-01&to=2026-04-30` on a
    list, for the fields its view names and no others.

    A view lists `filter_fields` (matched exactly; a yes-or-no field read
    with `flag`; a name ending `__isnull` asks whether there is one) and a
    `date_field` that `from` and `to` bound, both ends included. A value the field cannot hold is a 400 naming it, not a
    500 from the database.
    """

    # Asked of every list, whatever it filters by.
    ALWAYS = frozenset({"search", "page", "page_size", "ordering", "format"})

    def filter_queryset(self, request, queryset, view):
        params = request.query_params
        if getattr(view, "action", None) == "list":
            self._refuse_unknown(params, view)
        try:
            for name in getattr(view, "filter_fields", ()):
                if name not in params:
                    continue
                value = params[name]
                if name.endswith("__isnull"):
                    # ?credits__isnull=false: those that have one.
                    _field_at(queryset.model, name.removesuffix("__isnull"))
                    queryset = queryset.filter(**{name: flag(params, name, None)})
                    continue
                field = _field_at(queryset.model, name)
                if field.get_internal_type() == "BooleanField":
                    value = flag(params, name, None)
                elif field.is_relation and value == "":
                    name, value = f"{name}__isnull", True
                queryset = queryset.filter(**{name: value})
            date_field = getattr(view, "date_field", None)
            if date_field:
                # A moment is bounded by the plant's day it fell on.
                if _field_at(queryset.model, date_field).get_internal_type() == "DateTimeField":
                    date_field = f"{date_field}__date"
                for param, lookup in (("from", "gte"), ("to", "lte")):
                    if params.get(param):
                        day = to_date(params[param])
                        queryset = queryset.filter(**{f"{date_field}__{lookup}": day})
        except (ValueError, TypeError, DjangoValidationError) as error:
            said = " ".join(getattr(error, "messages", None) or [str(error)])
            raise DRFValidationError(f"Cannot filter by that: {said}")
        return queryset


def _refuse_unknown_params(params, view):
    """
    A list asked to narrow by something it does not narrow by says so.

    Ignored, `?meter=5` on a list that has no such filter answered every
    meter's readings, and a panel meant to show one meter's showed all of
    them, looking right. A view that reads a parameter itself names it in
    `extra_params`.
    """
    allowed = set(FieldFilter.ALWAYS) | set(getattr(view, "filter_fields", ()))
    allowed |= set(getattr(view, "extra_params", ()))
    if getattr(view, "date_field", None):
        allowed |= {"from", "to"}
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise DRFValidationError(
            f"This list cannot be narrowed by {', '.join(unknown)}; it can by "
            f"{', '.join(sorted(allowed - FieldFilter.ALWAYS)) or 'nothing but search'}.")


FieldFilter._refuse_unknown = staticmethod(_refuse_unknown_params)


class Ordering(OrderingFilter):
    """
    `?ordering=-invoice_date,number`, over the fields the view names in
    `ordering_fields` only: DRF's default offers every serializer field,
    and sorting a year of journal lines by a column with no index is a
    way to make the list slow on purpose. The key breaks ties, so a page
    boundary falls in the same place every time it is asked.
    """

    def get_default_valid_fields(self, queryset, view, context=None):
        return []

    def filter_queryset(self, request, queryset, view):
        ordering = self.get_ordering(request, queryset, view)
        if ordering and ordering != self.get_default_ordering(view):
            return queryset.order_by(*ordering, "-pk")
        return queryset


class Search(SearchFilter):
    """
    `?search=acme 1153` on a list: every word must appear in one of the
    fields the view names in `search_fields`, in any case.

    DRF's own search ORs every field, across joined tables, in one
    condition that no index can serve, and PostgreSQL then walks the list
    newest first testing each row in the hope of filling a page: a search
    that matched nothing read all 98,765 journal entries of five years
    (147 ms) and all 25,000 invoices (34 ms). Here each field is asked on
    its own, from its own index (the trigram indexes on numbers and
    references, the key of a related party), and the list is narrowed to
    what they found.

    A word so common that more than COMMON rows carry it is left to that
    newest-first walk after all, which fills a page from it at once.
    """

    COMMON = 2000

    def filter_queryset(self, request, queryset, view):
        fields = getattr(view, "search_fields", None)
        terms = self.get_search_terms(request)
        if not fields or not terms:
            return queryset
        model = queryset.model
        for term in terms:
            found = set()
            for path in fields:
                found.update(model._default_manager.filter(
                    self._matches(model, path, term)
                ).order_by().values_list("pk", flat=True)[:self.COMMON + 1])
                if len(found) > self.COMMON:
                    break
            if len(found) > self.COMMON:
                matches = Q()
                for path in fields:
                    matches |= self._matches(model, path, term)
                queryset = queryset.filter(matches)
            else:
                queryset = queryset.filter(pk__in=found)
        return queryset

    def _matches(self, model, path, term):
        head, _, rest = path.partition("__")
        if not rest:
            return Q(**{f"{head}__icontains": term})
        related = model._meta.get_field(head).related_model
        return Q(**{f"{head}__in": related._default_manager.filter(
            self._matches(related, rest, term)).values("pk")})



class RefusesWhatItWouldDrop(serializers.Serializer):
    """
    What a serializer would drop without a word, sent to it, is refused beside it with a 400: a key it has no
    field for (O573, not_a_field), and a list a record reads back only (its lines; O555, O565). The rest of this
    is about the second.

    DRF drops a read-only field it is sent without a word. A bill posted with `lines` instead of `new_lines` was
    made with none and refused only at posting, for having no value (O555); a quotation posted with one line of
    100 x 11.20 was made with none, 201, and so was a delivery and a recurring invoice (O565). One rule here, on
    the base every ModelSerializer in this codebase is written on, so a serializer written tomorrow cannot drop
    its lines either: audit_invariants (serializers_off_the_shared_base) reports one that is not on it.

    Only a list: a nested serializer with many=True, a related field with many=True (O575), a ListField, or a
    method field the serializer names in Meta.read_back_lists as returning one (O587: by name alone, `lines` or
    `*_lines`, a method field returning a list under any other name was dropped). audit_invariants
    (list_method_fields_undeclared) reports a method field whose getter plainly returns a list and is not named.
    Any other read-only field (an id, a total, a status) keeps DRF's behaviour and is ignored, so a screen or an
    integration that sends back what it read is not refused for it.

    Asked in to_internal_value, so the refusal stands beside the other fields' errors rather than after them.
    """

    def to_internal_value(self, data):
        refused = {**self.not_a_field(data), **self.read_back_only(data)}
        try:
            value = super().to_internal_value(data)
        except DRFValidationError as exc:
            if refused and isinstance(exc.detail, dict):
                raise DRFValidationError({**exc.detail, **refused}) from exc
            raise
        if refused:
            raise DRFValidationError(refused)
        return value

    # Sent by the browsable API's own form with every post; not the record's.
    NOT_THE_RECORDS = frozenset({"csrfmiddlewaretoken"})

    def not_a_field(self, data):
        """
        Each key `data` names that is no field of this serializer, with the words it is refused in (O573).

        DRF drops a key its serializer does not declare without a word, so a typo (`quantiy`) saved the record
        without the quantity and answered 201. A key read beside the serializer from the same body is named
        where it is read, and taken: on the viewset, body_beside_its_serializer, by the action reading it (a new
        party's `role`, read on create and refused on a change); in the context, body_beside, for a serializer an
        action makes itself (a coating's `lamination_gsm`). audit_invariants (body_read_beside_its_serializer)
        reports a key read there and not named. Asked of the serializer given the body only: a nested one's keys
        are its own fields.
        """
        if not hasattr(data, "keys"):
            return {}
        taken = set(self.fields) | self.NOT_THE_RECORDS
        if self.parent is None:
            beside = self.context.get("body_beside")
            if beside is None:
                view = self.context.get("view")
                beside = getattr(view, "body_beside_its_serializer", {}).get(getattr(view, "action", None), ())
            taken |= set(beside)
        fields = ", ".join(f"`{name}`" for name in sorted(self.fields) if not self.fields[name].read_only)
        return {key: [f"`{key}` is not a field of this record, and would be dropped without a word. It takes "
                      f"{fields or 'nothing'}."] for key in sorted(set(data.keys()) - taken)}

    def read_back_lists(self):
        """The method fields this serializer names as returning a list (Meta.read_back_lists)."""
        return tuple(getattr(getattr(self, "Meta", None), "read_back_lists", ()))

    def a_list(self, name, field):
        """Whether a read-only field is a list the record reads back: its lines, or anything like them."""
        if isinstance(field, (serializers.ListSerializer, serializers.ManyRelatedField, serializers.ListField)):
            return True
        return isinstance(field, serializers.SerializerMethodField) and name in self.read_back_lists()

    def read_back_only(self, data):
        """Each read-only list `data` names, with the words it is refused in."""
        if not hasattr(data, "keys"):
            return {}
        return {name: [self.read_back_words(name, field)] for name, field in self.fields.items()
                if field.read_only and name in data and self.a_list(name, field)}

    def read_back_words(self, name, field):
        if isinstance(field, (serializers.ManyRelatedField, serializers.SerializerMethodField)):
            # Records it points at (a deduction's covered bills), not lines added to it one by one.
            return f"`{name}` is what the record reads back, and nothing sent in it is kept: leave it out."
        if "new_lines" in self.fields and not self.fields["new_lines"].read_only:
            return (f"`{name}` is what the document reads back, and nothing sent in it is kept. Send a new "
                    "document's lines as `new_lines`; add one to a saved document on its own.")
        return (f"`{name}` is what the record reads back, and nothing sent in it is kept: make the record, "
                "then add each one to it on its own.")


class ModelSerializer(RefusesWhatItWouldDrop, serializers.ModelSerializer):
    """
    The ModelSerializer every serializer here is written on: a key it has no field for (O573) and a list it reads
    back only (O565), sent, are refused.
    """

    def get_unique_together_validators(self):
        """
        A flag the model's save() takes from the other rows (its TAKES_OVER, core.models.only_one: the address made
        primary clears the old one) is not refused before save() runs. DRF 3.18.3 asks such a conditional
        constraint up front, and a second address or contact made primary was refused, 400 (g102b, found on the
        pins g102 brought in). The database's constraint stays the floor beneath save().
        """
        taken = set(getattr(self.Meta.model, "TAKES_OVER", ()))
        validators = super().get_unique_together_validators()
        if not taken:
            return validators
        return [validator for validator in validators
                if not (validator.condition_fields and set(validator.condition_fields) <= taken)]


class Serializer(RefusesWhatItWouldDrop, serializers.Serializer):
    """
    The plain Serializer every one given a body is written on (O573): a follow-up sent `asigned_to` was planned for
    nobody, 201. audit_invariants (serializers_off_the_shared_base) reports one that is not on it.
    """
