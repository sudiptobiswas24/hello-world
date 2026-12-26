"""
Set one field on many rows of a list at once: POST /api/web/bulk/ {"endpoint": "/api/sales/invoices/", "ids": [...],
"field": "sales_rep", "value": 7}. GET /api/web/bulk/?endpoint=... says which fields that list offers this person.

Only a field the list's allow-list names (apps/core/settable.py), and each row exactly as one edit of it would be:
a PATCH of that one field to the record's own address, answered by its own viewset, as the person, under the same
permission, serializer, save() and row lock, in a transaction of its own. So whatever refuses the edit of one record
(a posted invoice, a follow-up that is done, a customer that is not the rep's) refuses that row, in the same words,
and the rest are changed; the answer lists the changed and the refused. Each changed row has its own line in its
history, through "api: bulk"; a refused row has none.

A request takes at most MOST_AT_ONCE rows (O865). Up to 200 rows were 200 edits in one request, with nothing shown
until the end; a server's timeout cut it off with the first rows changed and the person not told which. The screen
sends a longer choice MOST_AT_ONCE at a time, says how far it has got, and where a request fails, which rows were
changed and that the rest were not tried (views/BulkBar.tsx). A choice is still at most MOST_ROWS.
"""

import copy
import json

from django.http import QueryDict
from django.urls import Resolver404, resolve
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.history import acting_as
from apps.core.settable import endpoints_of, fields_of, model_of, picked_from

MOST_ROWS = 200  # one choice on the screen
MOST_AT_ONCE = 25  # one request: the screen sends a longer choice in turns (views/BulkBar.tsx MOST_AT_ONCE)
THROUGH = "api: bulk"


def _refused(where, message):
    raise ValidationError({where: [message]})


def _change_permission(model):
    return f"{model._meta.app_label}.change_{model._meta.model_name}"


def _serializer(endpoint):
    """The serializer the list's own viewset edits a record with."""
    cls = getattr(resolve(endpoint).func, "cls", None)
    return getattr(cls, "serializer_class", None)


def _label(model, name):
    try:
        words = str(model._meta.get_field(name).verbose_name)
    except Exception:  # noqa: BLE001 - a serializer-only field is named by its key
        words = name.replace("_", " ")
    return words[:1].upper() + words[1:]


def described(endpoint):
    """Each field the list offers: its key, its label, its kind and what it takes (choices, or a list to pick from)."""
    model, serializer = model_of(endpoint), _serializer(endpoint)
    fields = serializer().fields if serializer else {}
    found = []
    for name in fields_of(endpoint):
        field = fields.get(name)
        entry = {"key": name, "label": _label(model, name), "kind": "text"}
        if isinstance(field, serializers.ChoiceField):
            entry.update(kind="choice", choices=[[str(key), str(words)] for key, words in field.choices.items()])
        elif isinstance(field, serializers.RelatedField):
            related = model._meta.get_field(name).related_model
            lists = endpoints_of(related)
            endpoint_, query = picked_from(model, name) or (lists[0] if lists else "", {})
            entry.update(kind="ref", ref={"endpoint": endpoint_, "query": query,
                                          "permission": f"{related._meta.app_label}.view_{related._meta.model_name}"})
        elif isinstance(field, serializers.DateField):
            entry["kind"] = "date"
        elif isinstance(field, serializers.BooleanField):
            entry["kind"] = "bool"
        # Whether "nothing" is a value it takes: an empty text, or no row or day at all.
        entry["required"] = not (getattr(field, "allow_null", False) or getattr(field, "allow_blank", False))
        found.append(entry)
    return found


def _words(data):
    """A row's refusal as sentences: the serializer's or the model's own words, each beside its field's name."""
    if isinstance(data, dict):
        said = []
        for key, value in data.items():
            parts = value if isinstance(value, list) else [value]
            for part in parts:
                text = " ".join(_words(part)) if isinstance(part, (dict, list)) else str(part)
                said.append(text if key in ("detail", "non_field_errors", "__all__") else f"{key}: {text}")
        return said
    if isinstance(data, list):
        return [" ".join(_words(part)) if isinstance(part, (dict, list)) else str(part) for part in data]
    return [str(data)] if data else []


def change_one(request, endpoint, pk, field, value):
    """One row, as one edit of it: (True, None) or (False, [words])."""
    path = f"{endpoint}{pk}/"
    try:
        match = resolve(path)
    except Resolver404:
        return False, ["Not found."]
    if (getattr(match.func, "actions", None) or {}).get("patch") != "partial_update":
        return False, ["This record is not changed from its list."]
    body = json.dumps({field: value}).encode()
    asked = copy.copy(request._request)
    asked.META = {**request._request.META, "REQUEST_METHOD": "PATCH", "CONTENT_TYPE": "application/json",
                  "CONTENT_LENGTH": str(len(body)), "PATH_INFO": path, "QUERY_STRING": ""}
    asked.method, asked.path, asked.path_info = "PATCH", path, path
    asked.GET = QueryDict()
    asked._body, asked._read_started = body, True
    with acting_as(request=asked, through=THROUGH):
        answer = match.func(asked, *match.args, **match.kwargs)
    status = answer.status_code
    if 200 <= status < 300:
        return True, None
    data = getattr(answer, "data", None)
    if status == 404:
        return False, ["Not found, or not one you may change."]
    return False, _words(data) or [f"Refused ({status})."]


class BulkView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """The fields the list offers this person to set on many rows: none where it names none or they change none."""
        endpoint = request.query_params.get("endpoint", "")
        model = model_of(endpoint) if fields_of(endpoint) else None
        if model is None or not request.user.has_perm(_change_permission(model)):
            return Response({"fields": []})
        return Response({"fields": described(endpoint)})

    def post(self, request):
        data = request.data
        endpoint, ids, field = data.get("endpoint"), data.get("ids"), data.get("field")
        if not isinstance(endpoint, str) or not fields_of(endpoint) or model_of(endpoint) is None:
            _refused("endpoint", "Nothing on this list is set on many rows at once.")
        if field not in fields_of(endpoint):
            offered = ", ".join(fields_of(endpoint))
            _refused("field", f"{field!r} is not set on many rows from this list; it sets {offered}.")
        if "value" not in data:
            _refused("value", "Say what to set it to (null for nothing).")
        if not isinstance(ids, list) or not ids or not all(isinstance(pk, int) and not isinstance(pk, bool) and pk > 0
                                                           for pk in ids):
            _refused("ids", "Choose the rows: a list of their ids.")
        if len(set(ids)) > MOST_AT_ONCE:
            _refused("ids", f"{len(set(ids))} rows in one request is more than one takes ({MOST_AT_ONCE}); send them "
                            f"{MOST_AT_ONCE} at a time, so each answer says which were changed.")
        changed, refused = [], []
        # In order of id, so two people's changes lock rows in one order (CLAUDE.md, locks taken in two orders).
        for pk in sorted(set(ids)):
            done, words = change_one(request, endpoint, pk, field, data["value"])
            if done:
                changed.append(pk)
            else:
                refused.append({"id": pk, "words": words})
        return Response({"field": field, "changed": changed, "refused": refused})
