"""
Any list or report, downloaded as an Excel workbook of what its screen shows: POST /api/web/export/.

The screen sends what it shows: its columns' names and its rows, each cell typed (a figure, a day, a moment or
text), its foot of totals, and its narrowing in words. A list sends every row its narrowing finds, read page by
page from the list itself; a report the rows it drew. Only the screen knows what it shows: a report's rows are
worked out of its answer in the browser (flattened, renamed, given their own words), and a list's columns show
what their screen makes of a row ("Draft" where there is no number yet), which the server's rows do not say.

What the server decides is whether the person may have it, and how each cell is written. It reads the list or
report the screen names, as the person and with the screen's own narrowing, before it writes a byte: whatever
that answers (refused, not found, a narrowing it does not take), the download answers the same. So a download
takes exactly the permission of reading what it is a download of, through one path for every screen.

And it compares what it was sent with what it read (O855): the About sheet says "Read from" the list and
"Downloaded by" the person, and wrote both over rows typed into the request. A list is read whole, every row its
narrowing finds, and the screen sends each row's id and each column's field: the rows must be exactly the list's,
and every figure, day, moment or yes-or-no in a column must be what that row holds in that column's own field, not
somewhere else in the row (a row's id in its Total column). A list's foot is worked out of its rows, so each figure in
it must be its column's total over the rows. Words are the screen's own ("Draft"), and are not compared. A report's rows are worked out on its screen (a margin, a total of a group), so a report's figures are
looked for in its answer, and the columns holding any it does not hold are named on the About sheet as worked out
on the screen, not read; so is a total in its foot that is neither in the answer nor its column's total.

A figure is written as the exact text it arrived as (apps/core/xlsx.py), never through a float: an amount is a
number in Excel at its own places, a day is a date it sorts and filters by, a code that looks like a number
(a GSTIN, "0012") stays text.
"""

import copy
import datetime
import re
from decimal import Decimal

from django.http import QueryDict
from django.urls import Resolver404, resolve
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.core import xlsx

MOST_ROWS = 20_000
MOST_COLUMNS = 80
MOST_NOTES = 20
LONGEST_TEXT = 32_767  # Excel's own limit for one cell
# Excel keeps fifteen significant digits; a figure with more is written as its exact text instead.
EXCEL_DIGITS = 15
FIGURE = re.compile(r"^-?\d{1,18}(\.\d{1,8})?$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KINDS = {"text": 28, "status": 14, "money": 15, "quantity": 14, "number": 12, "date": 12, "moment": 17}


def _refused(where, message):
    raise ValidationError({where: [message]})


def read_as(request, endpoint, query):
    """
    Read `endpoint` as the person asking, with `query`, and say no as it would: a list is asked for its first
    row only, a report as the screen asked it. ("list", None) for a list, ("report", its answer's data) for a report.
    """
    if not isinstance(endpoint, str) or not endpoint.startswith("/api/") or "?" in endpoint or "#" in endpoint:
        _refused("endpoint", "Name the list or report as its API path, with its narrowing apart.")
    try:
        match = resolve(endpoint)
    except Resolver404:
        _refused("endpoint", f"{endpoint} is not a list or a report.")
    cls = getattr(match.func, "cls", None)
    actions = getattr(match.func, "actions", None)
    reads = (actions or {}).get("get") if actions is not None else ("get" if cls and hasattr(cls, "get") else None)
    if cls is None or not reads or cls is ExportView:
        _refused("endpoint", f"{endpoint} is not a list or a report.")
    if not isinstance(query, dict) or not all(isinstance(key, str) and isinstance(value, (str, int))
                                              for key, value in query.items()):
        _refused("query", "The screen's narrowing: names, each with its value as text.")
    if reads == "list":
        first = _asked(request, match, endpoint, {**query, "page": "1", "page_size": "1"})
        if isinstance(getattr(first, "data", None), list) and first.get("X-Total-Count") is not None:
            return "list", None
        # A report a viewset serves as its list (the margins, the inbox, rows worked out and not paged) is not rows
        # of a list read page by page: it is read as the screen asked it, and its figures looked for in its answer.
    return "report", getattr(_asked(request, match, endpoint, query), "data", None)


def _asked(request, match, endpoint, query):
    """`match`'s view asked GET with `query`, as the person: its answer, or the refusal it gave, as ours."""
    asked = copy.copy(request._request)
    asked.method = "GET"
    asked.GET = QueryDict(mutable=True)
    for name, value in query.items():
        asked.GET[name] = str(value)
    answer = match.func(asked, *match.args, **match.kwargs)
    status = answer.status_code
    if status in (401, 403):
        raise PermissionDenied("You may not read this list or report, so you may not download it.")
    if status == 404:
        raise NotFound(f"{endpoint} has nothing here to download.")
    if status == 400:
        raise ValidationError(getattr(answer, "data", None) or {"query": ["The list or report refused this narrowing."]})
    if status >= 300:
        _refused("endpoint", f"{endpoint} answered {status}; there is nothing to download.")
    return answer


def every_row(request, endpoint, query):
    """Every row the list finds with `query`, read page by page as the person, as the screen read them."""
    match = resolve(endpoint)
    rows, page = [], 1
    while True:
        answer = _asked(request, match, endpoint, {**query, "page": str(page), "page_size": "500"})
        got = answer.data if isinstance(answer.data, list) else []
        rows.extend(got)
        total = int(answer.get("X-Total-Count") or len(rows))
        if len(rows) > MOST_ROWS:
            _refused("rows", f"{total:,} rows is more than one download holds ({MOST_ROWS:,}); narrow the list first.")
        if not got or len(rows) >= total:
            return rows
        page += 1


def _comparable(value):
    """A value as it is compared: ("n", figure), ("d", day), ("t", moment in UTC), ("b", yes or no); None for words."""
    if isinstance(value, bool):
        return ("b", value)
    if isinstance(value, (int, Decimal)):
        return ("n", Decimal(value))
    if isinstance(value, float):
        return ("n", Decimal(repr(value)))
    if isinstance(value, datetime.datetime):
        moment = value if timezone.is_aware(value) else timezone.make_aware(value)
        return ("t", moment.astimezone(datetime.timezone.utc))
    if isinstance(value, datetime.date):
        return ("d", value)
    if isinstance(value, str):
        if FIGURE.match(value):
            return ("n", Decimal(value))
        if DAY.match(value):
            try:
                return ("d", datetime.date.fromisoformat(value))
            except ValueError:
                return None
        moment = _moment(value) if "T" in value else None
        return _comparable(moment) if moment is not None else None
    return None


def _held(value, found=None):
    """Every value `value` holds, through its nested rows and lists, as compared."""
    found = set() if found is None else found
    if isinstance(value, dict):
        for part in value.values():
            _held(part, found)
    elif isinstance(value, (list, tuple)):
        for part in value:
            _held(part, found)
    else:
        same = _comparable(value)
        if same is not None:
            found.add(same)
    return found


def _sent(value):
    """A cell the screen sent, as compared, where it is a figure, a day, a moment or a yes-or-no; None for words."""
    return None if isinstance(value, str) else _comparable(value)


def _shown(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    return str(value)


def _in_its_field(value):
    """What a row's own field holds, as compared: its value, and a moment's day as a day column shows it."""
    found = set()
    same = _comparable(value)
    if same is not None:
        found.add(same)
    if isinstance(value, str) and len(value) > 10 and DAY.match(value[:10]):
        try:
            found.add(("d", datetime.date.fromisoformat(value[:10])))
        except ValueError:
            pass
    return found


def _column_totals(rows, foot, labels):
    """
    The foot's figures that are not their column's total over the rows, by column: [(label, figure sent, total)].
    A cell the foot leaves empty or gives in words is the screen's own; a day, a moment or a yes-or-no is no total.
    """
    wrong = []
    for line in foot:
        for index, value in enumerate(line):
            same = _sent(value)
            if same is None:
                continue
            figures = [row[index] for row in rows if index < len(row) and (_sent(row[index]) or ("",))[0] == "n"]
            total = sum((_comparable(figure)[1] for figure in figures), Decimal(0))
            if same[0] != "n" or same[1] != total:
                wrong.append((labels[index], value, total))
    return wrong


def compare_with_the_list(request, endpoint, query, ids, rows, keys=None, foot=(), labels=()):
    """
    Refuse rows that are not the list's: the ids the screen sent must be exactly the rows the list finds with its
    narrowing, read as the person, and every figure, day, moment or yes-or-no in a column what that row holds in the
    column's own field (`keys`, the screen's columns' fields). A figure anywhere in the row was taken: a row's id
    sent in its Total column, or two columns swapped. And each figure in the foot its column's total over the rows.
    """
    listed = every_row(request, endpoint, query)
    again = "The list may have changed since the screen read it: download again."
    if len(listed) != len(rows):
        _refused("rows", f"The screen sent {len(rows):,} rows; {endpoint} finds {len(listed):,} with this narrowing. "
                         + again)
    keyed = all(isinstance(row, dict) and "id" in row for row in listed)
    if keyed:
        if not isinstance(ids, list) or len(ids) != len(rows):
            _refused("ids", "Send each row's id, as the list gave it, in the order of the rows.")
        by_id = {row["id"]: row for row in listed}
        if len(set(map(str, ids))) != len(ids) or set(map(str, ids)) != set(map(str, by_id)):
            _refused("ids", f"These are not the rows {endpoint} finds with this narrowing. " + again)
        by_text = {str(key): row for key, row in by_id.items()}
        theirs = [by_text[str(pk)] for pk in ids]
    else:
        theirs = listed
    keys = list(keys or [])
    for number, (cells, row) in enumerate(zip(rows, theirs), start=1):
        for index, value in enumerate(cells):
            same = _sent(value)
            if same is None:
                continue
            key = keys[index] if index < len(keys) else None
            if not isinstance(key, str) or not key:
                _refused("columns", f"Column {index + 1} holds figures, days or moments but names no field of "
                                    f"{endpoint}'s rows: send each column's field as its key.")
            if not isinstance(row, dict) or same not in _in_its_field(row.get(key)):
                _refused("rows", f"Row {number}: {_shown(value)} is not what {endpoint} holds for that row in "
                                 f"{key}. " + again)
    for label, value, total in _column_totals(rows, foot, labels):
        _refused("foot", f"The foot's {_shown(value)} under {label} is not its column's total over the rows "
                         f"({_shown(total)}): a list's foot is worked out of the rows it reads.")


def worked_out_on_the_screen(answer, rows, labels, foot=()):
    """
    The columns of a report holding a figure, day or moment its answer does not hold: the screen worked them out. And
    a total in its foot that is neither in the answer nor its column's total over the rows, named as the column's.
    """
    held = _held(answer)
    worked = []
    for index, label in enumerate(labels):
        if any(index < len(row) and (same := _sent(row[index])) is not None and same not in held for row in rows):
            worked.append(label)
    for label, value, _total in _column_totals(rows, foot, labels):
        if _sent(value) not in held and f"{label} (total)" not in worked:
            worked.append(f"{label} (total)")
    return worked


def _figure(text):
    """An exact figure from its text; a figure longer than Excel holds stays the text it is."""
    if not isinstance(text, str) or not FIGURE.match(text):
        return None
    value = Decimal(text)
    return value if len(value.as_tuple().digits) <= EXCEL_DIGITS else text


def _moment(text):
    try:
        moment = datetime.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if timezone.is_aware(moment) else timezone.make_aware(moment)


def cell(value):
    """
    A cell as the screen sent it, as the workbook writes it: {"n": "1250.50"} a figure, {"d": "2026-03-01"} a day,
    {"t": "2026-03-01T10:30:00+05:30"} a moment, a string text, a whole number a number, true or false Yes or No,
    null empty. Anything else is refused, never guessed at.
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, str):
        return value[:LONGEST_TEXT]
    if isinstance(value, dict) and len(value) == 1:
        (kind, text), = value.items()
        if kind == "n":
            figure = _figure(text)
            if figure is not None:
                return figure
            raise ValueError(f"{text!r} is not a figure: digits, a point and up to eight places.")
        if kind == "d":
            try:
                if isinstance(text, str) and DAY.match(text):
                    return datetime.date.fromisoformat(text)
            except ValueError:
                pass
            raise ValueError(f"{text!r} is not a day (yyyy-mm-dd).")
        if kind == "t":
            moment = _moment(text) if isinstance(text, str) else None
            if moment is not None:
                return moment
            raise ValueError(f"{text!r} is not a moment.")
    raise ValueError(f"{str(value)[:40]!r} is not a cell: a figure, a day, a moment or text.")


def _rows(rows, columns, where):
    if not isinstance(rows, list):
        _refused(where, "The rows: a list, each a list of cells.")
    if len(rows) > MOST_ROWS:
        _refused(where, f"{len(rows):,} rows is more than one download holds ({MOST_ROWS:,}); narrow the list first.")
    written = []
    for number, row in enumerate(rows, start=1):
        if not isinstance(row, list) or len(row) > columns:
            _refused(where, f"Row {number} has more cells than there are columns ({columns}).")
        try:
            written.append([cell(value) for value in row])
        except ValueError as wrong:
            _refused(where, f"Row {number}: {wrong}")
    return written


def _texts(values, where, most):
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > most or not all(isinstance(value, str) for value in values):
        _refused(where, f"Up to {most} lines of text.")
    return [value[:500] for value in values]


def _width(kind, label, rows, index):
    if kind != "text":
        return max(KINDS.get(kind, 14), min(len(label) + 2, 40))
    longest = max([len(label)] + [len(row[index]) for row in rows[:500]
                                  if index < len(row) and isinstance(row[index], str)])
    return min(max(10, longest + 2), 50)


def workbook(request, body):
    """The workbook a screen's download asks for, once its list or report has been read as the person."""
    if not isinstance(body, dict):
        _refused("non_field_errors", "Send the screen's title, columns and rows.")
    title = body.get("title")
    if not isinstance(title, str) or not title.strip():
        _refused("title", "Name what is downloaded: the screen's title.")
    title = title.strip()[:120]
    columns = body.get("columns")
    if not isinstance(columns, list) or not columns or len(columns) > MOST_COLUMNS or not all(
            isinstance(column, dict) and isinstance(column.get("label"), str)
            and isinstance(column.get("key", ""), str) and column.get("kind", "text") in KINDS for column in columns):
        _refused("columns", f"The columns: 1 to {MOST_COLUMNS}, each with its label and what it holds "
                            f"({', '.join(KINDS)}).")
    reads, answer = read_as(request, body.get("endpoint"), body.get("query") or {})
    rows = _rows(body.get("rows"), len(columns), "rows")
    foot = _rows([body["foot"]], len(columns), "foot") if body.get("foot") is not None else []
    narrowing = _texts(body.get("narrowing"), "narrowing", MOST_NOTES)
    notes = _texts(body.get("notes"), "notes", MOST_NOTES)
    labels = [column["label"][:255] or f"Column {index + 1}" for index, column in enumerate(columns)]
    worked = []
    if reads == "list":
        compare_with_the_list(request, body["endpoint"], body.get("query") or {}, body.get("ids"), rows,
                              keys=[column.get("key") for column in columns], foot=foot, labels=labels)
    else:
        worked = worked_out_on_the_screen(answer, rows, labels, foot)
    data = xlsx.Sheet(title, [[xlsx.Bold(label) for label in labels], *rows,
                              *[[xlsx.Bold(value) for value in line] for line in foot]],
                      widths=[_width(column.get("kind", "text"), label, rows, index)
                              for index, (column, label) in enumerate(zip(columns, labels))],
                      header=1, filters=True)
    user = request.user
    about = [[xlsx.Bold(title)], []]
    about += [["Narrowed by", line] for line in narrowing] or [["Narrowed by", "Nothing: every row the screen lists"]]
    about += [["Rows", len(rows)], ["Downloaded by", user.get_full_name() or user.get_username()],
              ["At", timezone.now()], ["Read from", body["endpoint"]]]
    if worked:
        about += [["Worked out on the screen", ", ".join(worked)]]
    about += [["Note", note] for note in notes]
    return xlsx.response(title, [data, xlsx.Sheet("About", about, widths=[16, 60])])


class ExportView(APIView):
    """POST: a screen's rows as an Excel workbook, once the list or report it shows has been read as the person."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        return workbook(request, request.data)
