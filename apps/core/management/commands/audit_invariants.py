"""
The half of the audit checklist a machine can run.

Everything here corresponds to a shape that has actually produced a
defect in this codebase. Nothing is here because it sounded like good
practice: a check that has never caught anything is noise that trains
people to ignore the output.
"""

import ast
import inspect
import re
import textwrap
from pathlib import Path

from django.apps import apps as django_apps
from django.core.management.base import BaseCommand, CommandError
from django.db import models

OUR_APPS = (
    "core", "accounting", "inventory", "sales", "purchasing", "hr",
    "assets", "manufacturing", "quality", "planning", "gst", "portal",
)

# Correction paths. A flow built only forwards is the single most
# productive defect shape in this codebase's history.
CORRECTION_METHODS = (
    "create_return", "create_credit_note", "create_debit_note", "void",
    "create_reversal", "recover_write_off", "withdraw_approval", "unmatch",
    "reopen", "unapply", "cancel",
)


def source_of(app_label):
    root = Path("apps") / app_label
    return {path: path.read_text(encoding="utf-8") for path in root.rglob("*.py")}


def app_sources():
    return {label: source_of(label) for label in OUR_APPS}


IMPORT_BLOCK = re.compile(
    r"^\s*(?:from\s+[\w.]+\s+)?import\s+(?:\([^)]*\)|[^\n]*)", re.M
)


def strip_imports(text):
    """
    The same text without its import statements.

    A module that re-exports its neighbours — which models.py does for
    every one of these — would otherwise make every helper in the app
    look used by something.
    """
    return IMPORT_BLOCK.sub("", text)


def non_test_text(sources):
    return "\n".join(
        text for path, text in sources.items() if "test" not in path.name
    )


def test_text(sources):
    return "\n".join(
        text for path, text in sources.items() if "test" in path.name
    )


def _function_tree(function):
    return ast.parse(textwrap.dedent(inspect.getsource(inspect.unwrap(function)))).body[0]


def _takes_only_list(tree):
    """The keys a literal takes_only names, or None: none called, or its names built at run time."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "takes_only":
            if any(isinstance(argument, ast.Starred) for argument in node.args[1:]):
                return None
            return {argument.value for argument in node.args[1:] if isinstance(argument, ast.Constant)}
    return None


class _BodyReads:
    """
    The keys a function reads from a request's body (O579): body.get("x"), body["x"], "x" in body, through any
    name the body is given (data = request.data), and through every function the body or the request is handed
    to, found in the caller's own module or imported in the caller (from apps.x import helper inside a method).
    A key passed in as a string (number(request.data, "net")) is followed too. A key held in a variable, a
    method on an object the caller made, and a serializer are not: those are left to the tests.
    """

    def __init__(self):
        self.known, self.reading = {}, set()

    def keys(self, function, view, bodies, requests, given=(), depth=0):
        """
        What `function` reads, kept for the next caller of the same helper: a set of marks seen only stopped
        recursion, and every action after the first that reached a shared helper read nothing from it.
        """
        function = inspect.unwrap(function)
        mark = (function, view, frozenset(bodies), frozenset(requests), given)
        if mark in self.known:
            return self.known[mark]
        if mark in self.reading or depth > 6:
            return set()  # a helper calling itself back
        self.reading.add(mark)
        try:
            found = self._keys(function, view, bodies, requests, given, depth)
        finally:
            self.reading.discard(mark)
        self.known[mark] = found
        return found

    def _keys(self, function, view, bodies, requests, given, depth):
        try:
            tree = _function_tree(function)
        except (OSError, TypeError, SyntaxError):
            return set()
        given, bodies = dict(given), set(bodies)
        grown = True
        while grown:
            grown = False
            for node in ast.walk(tree):
                if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                        and node.targets[0].id not in bodies and self._body(node.value, bodies, requests)):
                    bodies.add(node.targets[0].id)
                    grown = True
        imported = self._imported_within(tree)
        found = set()
        for node in ast.walk(tree):
            key = None
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("get", "getlist", "pop") and node.args
                    and self._body(node.func.value, bodies, requests)):
                key = node.args[0]
            elif isinstance(node, ast.Subscript) and self._body(node.value, bodies, requests):
                key = node.slice
            elif (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn))
                  and self._body(node.comparators[0], bodies, requests)):
                key = node.left
            if key is not None:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    found.add(key.value)
                elif isinstance(key, ast.Name) and key.id in given:
                    found.add(given[key.id])
            elif isinstance(node, ast.Call):
                found |= self._handed_on(node, function, view, imported, bodies, requests, given, depth)
        return found

    def _handed_on(self, call, function, view, imported, bodies, requests, given, depth):
        if getattr(call.func, "id", None) == "_run" and call.args:  # _run(helper, *args, **kwargs) calls helper
            call = ast.Call(func=call.args[0], args=call.args[1:], keywords=call.keywords)
        carried = [(position, argument) for position, argument in enumerate(call.args)
                   if self._body(argument, bodies, requests) or self._request(argument, requests)]
        carried += [(keyword.arg, keyword.value) for keyword in call.keywords
                    if keyword.arg and (self._body(keyword.value, bodies, requests)
                                        or self._request(keyword.value, requests))]
        if not carried:
            return set()
        callee = self._resolved(call.func, function, view, imported)
        if not inspect.isfunction(inspect.unwrap(callee) if callee is not None else None):
            return set()
        try:
            parameters = [argument.arg for argument in _function_tree(callee).args.args]
        except (OSError, TypeError, SyntaxError):
            return set()
        if isinstance(call.func, ast.Attribute) and parameters[:1] in (["self"], ["cls"]):
            parameters = parameters[1:]
        named = {}
        for position, argument in enumerate(call.args):
            if position < len(parameters):
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    named[parameters[position]] = argument.value
                elif isinstance(argument, ast.Name) and argument.id in given:
                    named[parameters[position]] = given[argument.id]
        for keyword in call.keywords:
            if keyword.arg and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                named[keyword.arg] = keyword.value.value
        their_bodies, their_requests = set(), set()
        for where, argument in carried:
            name = parameters[where] if isinstance(where, int) else where
            if isinstance(where, int) and where >= len(parameters):
                continue
            (their_bodies if self._body(argument, bodies, requests) else their_requests).add(name)
        on_self = isinstance(call.func, ast.Attribute) and getattr(call.func.value, "id", None) in ("self", "cls")
        return self.keys(callee, view if on_self else None, their_bodies, their_requests,
                         tuple(sorted(named.items())), depth + 1)

    @staticmethod
    def _request(node, requests):
        if isinstance(node, ast.Attribute) and node.attr == "request":  # self.request, in a view's perform_create
            return isinstance(node.value, ast.Name) and node.value.id == "self" and "self.request" in requests
        return isinstance(node, ast.Name) and node.id in requests

    def _body(self, node, bodies, requests):
        if isinstance(node, ast.Name):
            return node.id in bodies
        if isinstance(node, ast.Attribute) and node.attr == "data":
            return self._request(node.value, requests)
        if isinstance(node, ast.Call) and node.args and getattr(node.func, "id", None) == "dict":
            return self._body(node.args[0], bodies, requests)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "copy":
            return self._body(node.func.value, bodies, requests)
        return False

    @staticmethod
    def _imported_within(tree):
        import importlib

        found = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                try:
                    module = importlib.import_module(node.module)
                except ImportError:
                    continue
                for alias in node.names:
                    found[alias.asname or alias.name] = getattr(module, alias.name, None)
        return found

    @staticmethod
    def _resolved(expression, function, view, imported):
        if isinstance(expression, ast.Name):
            return imported.get(expression.id) or function.__globals__.get(expression.id)
        if isinstance(expression, ast.Attribute) and isinstance(expression.value, ast.Name):
            if expression.value.id in ("self", "cls"):
                return getattr(view, expression.attr, None) if view is not None else None
            holder = imported.get(expression.value.id) or function.__globals__.get(expression.value.id)
            if inspect.ismodule(holder) or inspect.isclass(holder):
                return getattr(holder, expression.attr, None)
        return None


class Command(BaseCommand):
    help = "Check the model-level invariants the audit checklist relies on."

    def add_arguments(self, parser):
        parser.add_argument(
            "--app", action="append", dest="apps",
            help="Limit to one or more app labels.",
        )

    def handle(self, *args, **options):
        labels = options["apps"] or list(OUR_APPS)
        # An app it does not read was a KeyError deep in the first check (--app web); it is refused here, in words
        # (O901).
        unread = [label for label in labels if label not in OUR_APPS]
        if unread:
            raise CommandError(f"audit_invariants reads {', '.join(OUR_APPS)}; it does not read "
                               f"{', '.join(unread)}.")
        sources = app_sources()
        all_code = "\n".join(non_test_text(s) for s in sources.values())
        all_tests = "\n".join(test_text(s) for s in sources.values())

        findings = []
        findings += self.unread_settings(all_code)
        findings += self.uncalled_helpers(labels, sources, all_code)
        findings += self.uncalled_model_methods(labels)
        findings += self.unlocked_stock_writers(labels, sources)
        findings += self.movements_in_another_unit(labels, sources)
        findings += self.unlocked_open_runs(labels, sources)
        findings += self.outbound_at_a_posted_figure(labels, sources)
        findings += self.movements_without_their_money(labels, sources)
        findings += self.movements_without_their_day(labels, sources)
        findings += self.unserialised_state_changes(labels, sources)
        findings += self.untested_corrections(all_code, all_tests)
        findings += self.mutable_posted_documents(labels, sources)
        findings += self.weighed_records_written_over_the_api(labels, sources)
        findings += self.named_draws_past_the_promise(labels, sources)
        # The same, widened to lines a route of their own writes (shared rule B).
        findings += self.lines_not_answering_to_their_document(labels, sources)
        findings += self.pay_inputs_not_holding_their_employee(labels, sources)
        findings += self.frozen_fields_uncovered(labels, sources)
        findings += self.unconstrained_numbers(labels)
        findings += self.corrections_outside_the_rule(labels)
        findings += self.corrections_kept_by_nothing(labels)
        findings += self.unsigned_money(labels)
        findings += self.greenwich_dates(labels, sources)
        findings += self.unsettable_fields(labels)
        findings += self.undeclared_actions(labels)
        findings += self.writes_around_the_mixin(labels)
        findings += self.serializers_off_the_shared_base(labels)
        findings += self.list_method_fields_undeclared(labels)
        findings += self.unscoped_party_reads(labels)
        findings += self.bodies_read_past_the_object_parser(labels)
        findings += self.creates_reading_the_body_by_hand(labels)
        findings += self.actions_reading_the_body_by_hand(labels)
        findings += self.takes_only_short_of_its_reads(labels)
        findings += self.body_read_beside_its_serializer(labels)
        findings += self.actions_named_after_a_verb(labels)
        findings += self.admin_only_rules(labels)
        findings += self.dead_class_attributes(labels, sources)
        findings += self.entries_kept_past_the_edit_guard(labels, sources)
        findings += self.kept_settings_read_live(labels, sources)
        findings += self.corrections_dated_without_the_rule(labels, sources)
        findings += self.correction_links_undated(labels, sources)
        findings += self.take_backs_unmarked(labels, sources)
        findings += self.reported_without_the_period(labels, sources)
        findings += self.bank_movements_unregistered(labels, sources)
        findings += self.plain_for_update(labels, sources)
        findings += self.numbers_kept_past_a_rollback(labels, sources)
        findings += self.sign_in_writes_unmarked()
        findings += self.posted_as_calculated(labels, sources)
        findings += self.shelf_read_before_lock(labels, sources)
        findings += self.per_unit_withdrawal_rates(labels, sources)
        findings += self.movements_written_around_save(labels, sources)
        findings += self.guard_bypasses_by_hand(labels, sources)
        findings += self.item_counting_changed_around_save(labels, sources)
        findings += self.arrivals_without_their_departure(labels, sources)
        findings += self.posted_admin_rule_copied(labels, sources)
        findings += self.release_past_the_gate(labels, sources)
        findings += self.allocations_counted_past_a_void(labels, sources)
        findings += self.drawdowns_from_todays_setting(labels, sources)
        findings += self.opening_kinds_brought_in_twice()
        findings += self.opening_kinds_read_their_own_flags()
        findings += self.writes_without_an_event()
        findings += self.imports_against_the_module_graph(sources)
        # Every app answers requests, not only those the other checks read: the office's own reports (apps/web)
        # read a margin from the query unseen (review_sechr F2).
        others = [] if options["apps"] else sorted(
            path.name for path in Path("apps").iterdir()
            if path.is_dir() and (path / "__init__.py").exists() and path.name not in OUR_APPS)
        everywhere = {**sources, **{label: source_of(label) for label in others}}
        findings += self.pdfs_outside_the_shared_head(everywhere)
        findings += self.numbers_read_around_the_reader([*labels, *others], everywhere)
        findings += self.lookups_that_answer_500([*labels, *others], everywhere)

        if not findings:
            self.stdout.write(self.style.SUCCESS("No invariant findings."))
            return
        for shape, detail in findings:
            self.stdout.write(f"{self.style.WARNING(shape)}: {detail}")
        self.stdout.write("")
        self.stdout.write(self.style.WARNING(f"{len(findings)} finding(s)."))

    # A helper nothing calls is not always a defect. These are the ones
    # that are genuinely for callers this repository does not contain,
    # with the reason, so the check stays worth reading.
    CALLED_FROM_OUTSIDE = {
        "core.to_date": "date coercion, used as an expression everywhere",
        "core.app_sources": "the auditor's own plumbing",
        "core.source_of": "the auditor's own plumbing",
        "core.non_test_text": "the auditor's own plumbing",
        "core.test_text": "the auditor's own plumbing",
        "core.exception_handler": "named in settings, never called by name",
        "inventory.describe_plan": "for a pick list a UI will render",
        "inventory.hours_by_account": "a report, for whatever asks",
        "planning.parse_month": "called by the CSV importer in apps/imports, which is not audited",
        "core.yes_no": "a CSV cell reader (csvrows.py) the importer in apps/imports uses; the punch file does not",
        "assets.register_against_ledger": "the daily health check's footing (apps/web/health.py), which is not audited",
        "hr.statutory_gaps": "go_live_check's line per statutory engine (apps/imports/management), which is not audited",
        "core.todos_from_before_the_rule": "go_live_check's line on to-dos from before core 0047 (O457; apps/imports/management), which is not audited",


        "core.tables_without_their_trigger": "the daily health check's (apps/web/health.py), which is not audited",
        "inventory.left_without_papers": "the daily health check's (apps/web/health.py), which is not audited",
        "core.fields_of": "the bulk update's allow-list (apps/web/bulk.py), which is not audited",
        "core.model_of": "the bulk update's allow-list (apps/web/bulk.py), which is not audited",
        "core.picked_from": "the bulk update's field list (apps/web/bulk.py), which is not audited",
        "core.endpoints_of": "the bulk update's field list (apps/web/bulk.py), which is not audited",
    }

    # The module graph as CLAUDE.md's architecture rules write it down: what an app may not import, at module level
    # or inside a function. The dependent side holds the pointer and the graph is acyclic: core is the kernel and
    # imports no module; accounting serves both trading modules and imports neither; assets depends on accounting
    # and core only; manufacturing, purchasing and sales depend on inventory, never the other way round (the
    # weighing once pointed at a scale reading: g25).
    IMPORTS_FORBIDDEN = {
        "core": tuple(app for app in OUR_APPS if app != "core"),
        "accounting": ("sales", "purchasing"),
        "assets": tuple(app for app in OUR_APPS if app not in ("assets", "accounting", "core")),
        "inventory": ("manufacturing", "purchasing", "sales"),
    }
    # Files that read every app on purpose, with the reason.
    IMPORTS_ALLOWED_IN = {
        "apps/core/management/commands/audit_invariants.py": "the auditor reads every app to check it",
    }

    def imports_against_the_module_graph(self, sources):
        """Any import, anywhere in a module (a function's own included), of an app its app may not depend on."""
        import ast

        findings = []
        for label, forbidden in self.IMPORTS_FORBIDDEN.items():
            for path, text in sorted(sources.get(label, {}).items()):
                if "test" in Path(path).name or str(path) in self.IMPORTS_ALLOWED_IN:
                    continue
                for node in ast.walk(ast.parse(text)):
                    names = ([node.module or ""] if isinstance(node, ast.ImportFrom)
                             else [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
                    for name in names:
                        if any(name == f"apps.{other}" or name.startswith(f"apps.{other}.") for other in forbidden):
                            findings.append(("import against the module graph",
                                             f"{path}:{node.lineno} imports {name}: {label} may not depend on it."))
        return findings

    # A page built anywhere but the one shared head (apps/core/documents.py render_document) prints without the
    # company's logo and letterhead: the logo is uploaded once and every PDF carries it (w2, print templates).
    PDF_BUILDERS = re.compile(r"\bSimpleDocTemplate\b|\bBaseDocTemplate\b|\bcanvas\.Canvas\b|reportlab\.pdfgen")
    SHARED_HEAD = "apps/core/documents.py"

    def pdfs_outside_the_shared_head(self, sources):
        """A PDF built outside render_document: it would print without the logo and letterhead every page carries."""
        findings = []
        for _label, files in sorted(sources.items()):
            for path, text in sorted(files.items()):
                if "test" in Path(path).name or str(path) in (self.SHARED_HEAD, *self.IMPORTS_ALLOWED_IN):
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    if self.PDF_BUILDERS.search(line) and not line.lstrip().startswith("#"):
                        findings.append(("pdf built outside the letterhead",
                                         f"{path}:{number} builds a PDF itself; print it through "
                                         "apps.core.documents.render_document, whose head carries the logo."))
        return findings

    RAW_WRITE = re.compile(r"""execute(?:many)?\(\s*[rfbu]*["']{1,3}\s*(?:INSERT|UPDATE|DELETE|TRUNCATE|MERGE)\b""", re.I)

    def writes_without_an_event(self, sources=None, models=None):
        """
        A record written with no line in the edit log (Companies (Accounts) Rules 2014, rule 3(1): an edit log of
        each change, that cannot be disabled). Every save, delete, link and bulk write through the ORM writes
        one (apps/core/history.py), so what is left is what goes around the ORM: raw SQL that writes (only the
        books' own tables are caught by the database, and only on PostgreSQL), and a model that takes itself out
        of the log. An AuditModel never may; the bulk writes' wrappers must still be on.
        """
        from apps.core.history import edit_logged, installed
        from apps.core.models import AuditModel

        findings = []
        if sources is None:
            sources = {}
            for root in Path("apps").iterdir():
                if (root / "__init__.py").exists():
                    sources.update(source_of(root.name))
        for path, text in sorted(sources.items(), key=lambda pair: str(pair[0])):
            if "test" in path.name or "migrations" in path.parts:
                continue
            for match in self.RAW_WRITE.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                findings.append(("writes_without_an_event",
                                 f"{path}:{line} writes by raw SQL, which leaves no line in the edit log: write "
                                 f"through the ORM"))
        if models is None:
            models = django_apps.get_models()
            if not installed():
                findings.append(("writes_without_an_event", "QuerySet.update/bulk_create/bulk_update are not the "
                                                            "edit log's (apps.core.history.install)"))
        for model in models:
            if issubclass(model, AuditModel) and (not edit_logged(model) or getattr(model, "not_edit_logged", None)):
                findings.append(("writes_without_an_event",
                                 f"{model._meta.label} ({model.__name__}) is an AuditModel the edit log leaves out "
                                 f"({getattr(model, 'not_edit_logged', '')!r}): every AuditModel is logged"))
        return findings

    # -- shape 2: inert feature ------------------------------------------
    def uncalled_helpers(self, labels, sources, code):
        """
        A module-level function nothing outside its own file calls.

        The shape that has now produced six findings here, and the one a
        probe cannot see: FEFO lot allocation, bin routing and put-away
        were each built, tested, and called by no document, so a delivery
        demanded the answers by hand and the algorithms never ran.

        Tests do not count as callers. A feature exercised only by its
        own tests is a feature the product does not use.
        """
        findings = []
        without_imports = strip_imports(code)
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or path.name == "__init__.py":
                    continue
                if "migrations" in path.parts:
                    continue
                for match in re.finditer(r"^def ([a-z][a-z0-9_]*)\(", text, re.M):
                    name = match.group(1)
                    if name.startswith("_"):
                        continue
                    key = f"{label}.{name}"
                    if key in self.CALLED_FROM_OUTSIDE:
                        continue
                    # Every mention in non-test code. One means only
                    # the definition, and the function is dead.
                    #
                    # Mentions rather than calls, because
                    # `_run(stock_ledger, item)` passes the function by
                    # reference and never writes its name followed by a
                    # bracket — the first version of this check reported
                    # three such helpers as dead. Imports are stripped, or
                    # the re-export block in models.py would make every
                    # helper look used. And a caller in the same file
                    # counts: a helper used by its own neighbours is used,
                    # which the second version of this check denied and
                    # so flagged half the codebase.
                    mentions = len(re.findall(rf"\b{re.escape(name)}\b", without_imports))
                    if mentions <= 1:
                        findings.append((
                            "uncalled helper",
                            f"{key}() is defined in {path.name} and called by nothing "
                            "outside it — built, and not wired to anything.",
                        ))
        return findings

    # Methods nothing calls, each on the register (docs/RISKS.md) until the commit that wires or removes it
    # takes it off here, as DELETABLE_REPORTED does for its shape.
    UNCALLED_REPORTED = {
    }

    # Methods Django, DRF or the admin call on a model by their name, never written as a call in our code.
    CALLED_BY_DJANGO = frozenset({
        "save", "delete", "clean", "clean_fields", "full_clean", "validate_unique", "validate_constraints",
        "get_absolute_url", "natural_key", "refresh_from_db", "from_db", "check",
    })

    @staticmethod
    def method_corpus():
        """
        Every place a model's method can be asked for by name: the code under apps/ (the unaudited apps
        included: a caller there is a caller), less tests and migrations, and the templates, which read
        an attribute by name. Less this file too, whose exemption keys name what they exempt.
        """
        here = Path(__file__).resolve()
        texts = []
        for path in sorted(Path("apps").rglob("*")):
            if not path.is_file() or "migrations" in path.parts or "test" in path.name:
                continue
            if path.suffix == ".py" and path.resolve() != here:
                texts.append(path.read_text(encoding="utf-8"))
            elif path.suffix in (".html", ".txt") and "templates" in path.parts:
                texts.append(path.read_text(encoding="utf-8"))
        return "\n".join(texts)

    @staticmethod
    def our_model_classes(labels):
        """Each concrete model in these apps, and each abstract base or mixin of ours it is built on, once."""
        seen = {}
        for model in django_apps.get_models():
            for cls in model.__mro__:
                parts = cls.__module__.split(".")
                if len(parts) > 1 and parts[0] == "apps" and parts[1] in labels and cls not in seen:
                    seen[cls] = parts[1]
        return [(label, cls) for cls, label in seen.items()]

    def uncalled_model_methods(self, labels, classes=None, corpus=None):
        """
        A public method or property on a model that nothing asks for (O320).

        uncalled_helpers reads module-level functions only, so a method escaped it: a planning run's
        list of fenced orders and of messages into the frozen zone, a unit's conversion to its base,
        each built and tested and asked by nothing. Asked means named anywhere outside a test, a
        string included: a serializer's field list or source, the admin's list_display and a
        template all ask by name. A name two classes define counts its definitions out, so one
        caller of either keeps both: the check reads words, not types.
        """
        if classes is None:
            classes = self.our_model_classes(labels)
        if corpus is None:
            corpus = self.method_corpus()
        # Counted once for the whole corpus: a search per name over every file took minutes.
        from collections import Counter
        mentions = Counter(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", corpus))
        mentions.subtract(Counter(re.findall(r"\bdef ([A-Za-z_][A-Za-z0-9_]*)\(", corpus)))
        findings, defined = [], set()
        for label, cls in sorted(classes, key=lambda pair: (pair[0], pair[1].__name__)):
            for name, value in vars(cls).items():
                if name.startswith("_") or name in self.CALLED_BY_DJANGO:
                    continue
                function = value.fget if isinstance(value, property) else getattr(value, "__func__", value)
                if not inspect.isfunction(function):
                    continue
                function = inspect.unwrap(function)
                key = f"{label}.{cls.__name__}.{name}"
                defined.add(key)
                if key in self.CALLED_FROM_OUTSIDE or key in self.UNCALLED_REPORTED:
                    continue
                if mentions[name] <= 0:
                    try:
                        where = f"{Path(inspect.getsourcefile(function)).name}:{inspect.getsourcelines(function)[1]}"
                    except (OSError, TypeError):
                        where = cls.__module__
                    findings.append((
                        "uncalled method",
                        f"{key}() ({where}) is asked for by nothing outside its tests: built, and not wired "
                        "to anything. Wire it, remove it, or say in CALLED_FROM_OUTSIDE who calls it by name.",
                    ))
        # An exemption for a method no longer there is a reason outliving its subject.
        findings += [("stale exemption", f"{key} is exempted as an uncalled method that no longer exists: "
                                         "take it off the list that names it.")
                     for key in sorted({*self.CALLED_FROM_OUTSIDE, *self.UNCALLED_REPORTED})
                     if key.count(".") == 2 and key.split(".")[0] in labels and key not in defined]
        return findings

    # Files that write stock without holding a position, with the reason.
    WRITES_STOCK_UNLOCKED = {
        "inventory/locking.py": "defines the lock",
        "core/audit_invariants.py": "contains the phrase it searches for, not the call",
    }

    def unlocked_stock_writers(self, labels, sources):
        """
        A file that writes the stock ledger and never holds a position.

        Every posting path has the same shape — read what is on the
        shelf, decide, write — and between the read and the write another
        transaction can do the same. Two shipments of the last ten units
        both find ten and both post. No test can find this, because a
        test suite is single-threaded and the window never opens, so the
        check has to be mechanical or it is nothing.
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                key = f"{label}/{path.name}"
                if key in self.WRITES_STOCK_UNLOCKED:
                    continue
                if "StockMovement.objects.create" not in text:
                    continue
                # A call, not a mention: an import line names the helper
                # too, so matching the name alone passes a file that
                # imports it and never uses it. The first version of this
                # check did exactly that.
                if re.search(r"\block_positions?\(", text):
                    continue
                findings.append((
                    "unlocked stock writer",
                    f"{key} writes stock movements and never holds a position — "
                    "two documents can read the same shelf and both post.",
                ))
        return findings

    # Stock movements written in a unit other than their item's, with why
    # the quantity and the cost are both in that unit.
    WRITTEN_IN_ANOTHER_UNIT = {
        "purchasing.GoodsReceipt.post": "the received quantity and the agreed price are both "
                                        "per order-line unit, and the movement restates the pair",
        "purchasing.GoodsReceipt._move_consignment": "at no cost: the unit carries no value",
        "purchasing.draw_consignment": "at no cost: the unit carries no value",
    }

    def movements_in_another_unit(self, labels, sources):
        """
        A stock movement takes its quantity and its cost in the unit it
        names, and restates the pair into the item's stocking unit. Named
        in the document's unit with a cost per stocking unit, the pair is
        restated a factor off: half a tonne of tape went onto the shelf at
        45.86 while the ledger took 45,855.67. A movement is written in its
        item's own unit, or says here why its pair is in another.
        """
        findings, used = [], set()
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                if "StockMovement.objects.create" not in text:
                    continue

                def walk(node, scope):
                    for child in ast.iter_child_nodes(node):
                        if isinstance(child, (ast.ClassDef, ast.FunctionDef)):
                            walk(child, scope + [child.name])
                            continue
                        if isinstance(child, ast.Call) and ast.unparse(child.func) == "StockMovement.objects.create":
                            given = {k.arg: ast.unparse(k.value) for k in child.keywords if k.arg}
                            item, uom = given.get("item"), given.get("uom")
                            if uom != f"{item}.uom":
                                key = ".".join([label] + scope)
                                if key in self.WRITTEN_IN_ANOTHER_UNIT:
                                    used.add(key)
                                else:
                                    findings.append((
                                        "movement in another unit",
                                        f"{label}/{path.name}:{child.lineno} writes {item} in {uom}: "
                                        f"write it in {item}.uom, with the quantity and the cost "
                                        "per that unit, or say why here.",
                                    ))
                        walk(child, scope)

                walk(ast.parse(text), [])
        findings += [("stale exemption", f"{key} writes its movements in its item's unit now; "
                                         "take it off WRITTEN_IN_ANOTHER_UNIT.")
                     for key in sorted(set(self.WRITTEN_IN_ANOTHER_UNIT) - used)
                     if key.split(".")[0] in labels]
        return findings

    def movements_without_their_money(self, labels, sources):
        """
        A stock movement written without `value=`, the money its document
        booked (O269). The shelf is the sum of its movements' money and the
        ledger the sum of its documents' paisas; a writer that leaves it out
        has the movement guess, and a guess is a rate multiplied back up:
        one kilo written off at an average of 10.005 moved the shelf 10.005
        and the books 10.00. Every writer says what it booked, in the same
        call, so a new path cannot leave it out.

        This sees two spellings and is the early word only: the rule is
        StockMovement.save (refuse_a_guess_from_application_code), which
        refuses a goods movement application code wrote without its money
        however the call was spelt (O326).
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                if "StockMovement" not in text:
                    continue
                for node in ast.walk(ast.parse(text)):
                    if not isinstance(node, ast.Call):
                        continue
                    if ast.unparse(node.func) not in ("StockMovement.objects.create", "StockMovement"):
                        continue
                    if any(keyword.arg == "value" for keyword in node.keywords):
                        continue
                    if any(keyword.arg is None for keyword in node.keywords):
                        continue  # **fields: what it passes cannot be read here
                    findings.append((
                        "movement without its money",
                        f"{label}/{path.name}:{node.lineno} writes a stock movement without value=: "
                        "say what its document booked to the inventory account, to the paisa.",
                    ))
        return findings

    def movements_without_their_day(self, labels, sources):
        """
        A stock movement written without `booked_on=`, the day its
        document's entry is dated (O700). The shelf moves at the clock and
        the entry on the document's day; an as-at report reads the day
        booked, and a writer that leaves it out has the movement count on the
        clock's day: a write-off dated the 2nd and posted on the 3rd left the
        shelf 16.00 above the ledger as at the 2nd.

        The early word only, as movements_without_their_money is: the rule is
        StockMovement._settle_day, which refuses a movement application code
        wrote without its day however the call was spelt, and any day after
        the one it moved on or still to come (O701).
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                if "StockMovement" not in text:
                    continue
                for node in ast.walk(ast.parse(text)):
                    if not isinstance(node, ast.Call):
                        continue
                    if ast.unparse(node.func) not in ("StockMovement.objects.create", "StockMovement"):
                        continue
                    if any(keyword.arg in ("booked_on", None) for keyword in node.keywords):
                        continue  # said, or **fields, which cannot be read here
                    findings.append((
                        "movement without its day",
                        f"{label}/{path.name}:{node.lineno} writes a stock movement without booked_on=: "
                        "say the day its document's entry is dated.",
                    ))
        return findings

    # Outbound movements that never ask what leaving costs, with why that
    # is right for them.
    OUTBOUND_UNPRICED = {
        "inventory.StockTransferStep.reverse": "a hop back moves exactly the money the hop carried, "
                                               "both legs, and books nothing",
        "manufacturing._movement": "a customer's own material, held and handed back at no cost",
        "purchasing.draw_consignment": "a vendor's consignment, held at no cost until bought",
        "purchasing.GoodsReceipt._move_consignment": "a vendor's consignment, at no cost",
    }

    def outbound_at_a_posted_figure(self, labels, sources):
        """
        A movement that takes stock off the shelf, written by a function
        that never asks cost_of_removing(). The replay takes off the
        shelf's own figure whatever the movement says, so the ledger has
        to be told that figure: voids that wrote back the posted cost left
        the inventory account 20,855.67, 390.76 and 816.33 away from the
        shelf, and a re-batch's void moved the shelf's value with no
        journal at all.
        """
        findings, used = [], set()
        asks = ("cost_of_removing", "unit_cost_for")
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                if "StockMovement.objects.create" not in text:
                    continue

                def walk(node, scope):
                    for child in ast.iter_child_nodes(node):
                        if isinstance(child, (ast.ClassDef, ast.FunctionDef)):
                            walk(child, scope + [child])
                            continue
                        if isinstance(child, ast.Call) and ast.unparse(child.func) == "StockMovement.objects.create":
                            given = {k.arg: ast.unparse(k.value) for k in child.keywords if k.arg}
                            kind = given.get("movement_type", "")
                            function = next((s for s in reversed(scope) if isinstance(s, ast.FunctionDef)), None)
                            if ("ISSUE" in kind or "TRANSFER_OUT" in kind) and function is not None \
                                    and not any(word in ast.unparse(function) for word in asks):
                                key = ".".join([label] + [s.name for s in scope])
                                if key in self.OUTBOUND_UNPRICED:
                                    used.add(key)
                                else:
                                    findings.append((
                                        "outbound at a posted figure",
                                        f"{label}/{path.name}:{child.lineno} {function.name}() takes "
                                        f"{given.get('item')} off the shelf without asking "
                                        "cost_of_removing(): the ledger and the shelf will differ "
                                        "by whatever the shelf has moved.",
                                    ))
                        walk(child, scope)

                walk(ast.parse(text), [])
        findings += [("stale exemption", f"{key} asks what leaving costs now, or no longer takes "
                                         "stock off; take it off OUTBOUND_UNPRICED.")
                     for key in sorted(set(self.OUTBOUND_UNPRICED) - used)
                     if key.split(".")[0] in labels]
        return findings

    # Asked unheld on purpose, or reported, with the reason ("label/file:Class.method").
    OPEN_RUN_READ_ELSEWHERE = {
        "planning/mrp.py:work_order_demand": "a plan's demand, read: nothing is posted against the run",
    }
    RUN_OR_ORDER = re.compile(r"(order|run)$")

    def _asks_if_open(self, node):
        """The run or order `node` asks open, as text, or None: is_open(), or its status against RELEASED."""
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "is_open"
                and self.RUN_OR_ORDER.search(ast.unparse(node.func.value))):
            return ast.unparse(node.func.value)
        if isinstance(node, ast.Compare) and "RELEASED" in ast.unparse(node):
            # A run's own status (WorkOrderStatus) through any receiver, `wo` or `job` as well as `order`
            # (O46 review F3); a RELEASED of no named kind only of something called an order or a run.
            any_receiver = "WorkOrderStatus.RELEASED" in ast.unparse(node)
            for side in (node.left, *node.comparators):
                if (isinstance(side, ast.Attribute) and side.attr == "status"
                        and (any_receiver or self.RUN_OR_ORDER.search(ast.unparse(side.value)))):
                    return ast.unparse(side.value)
        return None

    def unlocked_open_runs(self, labels, sources):
        """
        A run asked whether it is open by something not holding it. Every
        posting held its run before asking; the voids asked through a
        helper that did not, and a void that read "released" while the
        close summed the run, document and all, committed its reversal
        into work in progress after the close had cleared it. A function
        that asks an order or a run is_open(), or compares its status to
        RELEASED (O46: the station clock and job work did, and were found
        only by reading), holds it there: lock_rows(), or a
        select_for_update of its own.
        """
        findings, used, read = [], set(), set()
        for label in labels:
            for path, text in sorted(sources[label].items()):
                read.add(f"{label}/{path.name}")
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts or (
                        ".is_open()" not in text and "RELEASED" not in text):
                    continue
                tree = ast.parse(text)
                qualified = self._qualified(tree)
                for fn in ast.walk(tree):
                    if not isinstance(fn, ast.FunctionDef):
                        continue
                    body = ast.unparse(fn)
                    if "lock_rows(" in body or "_lock(" in body or "select_for_update" in body:
                        continue
                    key = f"{label}/{path.name}:{qualified[fn]}"
                    # A method holds its own row when it is @serialised; is_open() is the question itself,
                    # asked of whoever calls it.
                    holds_self = fn.name == "is_open" or any(
                        ast.unparse(decorator).startswith("serialised(") for decorator in fn.decorator_list)
                    for node in ast.walk(fn):
                        asked = self._asks_if_open(node)
                        if asked is None or (asked == "self" and holds_self):
                            continue
                        if key in self.OPEN_RUN_READ_ELSEWHERE:
                            used.add(key)
                            continue
                        findings.append((
                            "open run read unheld",
                            f"{label}/{path.name}:{node.lineno} {fn.name}() asks "
                            f"{asked} whether it is open without "
                            "holding it: lock_rows() it first, as every posting does.",
                        ))
        findings += [("stale exemption", f"OPEN_RUN_READ_ELSEWHERE names {key}, which no longer asks unheld")
                     for key in sorted(set(self.OPEN_RUN_READ_ELSEWHERE) - used) if key.split(":")[0] in read]
        return findings

    # Not state changes: the guards themselves, and what Python calls.
    NOT_A_STEP = re.compile(r"^(save|delete|clean|clean_fields|full_clean|validate_\w*|__\w+__)$")
    # State changes that take no row lock of their own, and why that is right.
    SERIALISED_ELSEWHERE = {
        "accounting.PostedTaxDocumentMixin.record_taxes": "the last step of its document's post, which holds the lock",
        "inventory.StockAdjustmentLine.post": "called only by its adjustment's post, which holds the adjustment",
        "inventory.StockAdjustmentLine.reverse": "called only by its adjustment's void, which holds the adjustment",
        "inventory.StoreIssueLine.post": "called only by its issue's post, which holds the issue and its indent",
        "inventory.StoreReturnLine.post": "called only by its return's post, which holds the return and the issue "
                                          "lines it takes back",
        "inventory.StockTransferLine.move": "called only by its transfer's dispatch and receive, which hold the transfer "
                                            "and lock every shelf it moves between",
        "inventory.StockTransferStep.reverse": "called only by its transfer's cancel, which holds the transfer",
        "purchasing.GoodsReceiptLine.advance": "decides only on stock: it holds every shelf on the route before reading "
                                               "what is where, and changes nothing on the line",
        "sales.Invoice.email_to_customer": "decides nothing a send changes: a second press is a second mail",
        "sales.Lead.email_them": "decides nothing a send changes: a second press is a second mail",
        "sales.Delivery.record_receipt": "the customer's own receipt, written as given: a second writes the same fact",
        "sales.Delivery.record_transport": "the lorry's papers, written as given: a second writes the same fact",
        "sales.Quotation.accept": "its conversion, _convert_to_order, holds the quote and asks again",
    }

    def unserialised_state_changes(self, labels, sources):
        """
        A step a record takes that reads its state and then writes, with
        no row lock.

        Two people pressing the same button both read "not yet" and both
        go: two orders from one accepted quote, two backorders from one
        delivery, a transfer's stock taken off the shelf twice, a
        settlement discount written off twice. A test suite is single
        threaded and never sees it, so this asks the code: a state change
        must be @serialised, take lock_rows itself, or say here why not.
        """
        findings, exempted = [], set()
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                tree = ast.parse(text)
                for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
                    bases = {getattr(base, "id", getattr(base, "attr", "")) for base in cls.bases}
                    if not any(base in ("AuditModel", "Model") or base.endswith(("Model", "Mixin")) for base in bases) \
                            or any(base.endswith(("ViewSet", "Serializer", "Admin")) for base in bases):
                        continue
                    methods = {node.name: node for node in cls.body if isinstance(node, ast.FunctionDef)}
                    text_of = {name: ast.unparse(node) for name, node in methods.items()}

                    def locked(name):
                        decorators = {ast.unparse(d.func if isinstance(d, ast.Call) else d)
                                      for d in methods[name].decorator_list}
                        # Not lock_positions: it holds shelves, not the record, and dispatch() read its own
                        # status before taking it. hold_apart() holds the record's calls one at a time without a
                        # row lock (a station's sign-in, O693): two presses wait for each other there too.
                        return "serialised" in decorators or "lock_rows(" in text_of[name] \
                            or "hold_apart(" in text_of[name]

                    # What writes with no lock, counting what a method hands to the class's own
                    # helpers: dispatch() wrote nothing itself and everything through
                    # _move_out(), and was missed for it. A helper that locks is a locked write,
                    # whoever calls it: reject() decides nothing _decide() does not ask again.
                    writes = {name for name in methods if not locked(name) and re.search(
                        r"\.(save|create|update|post|delete|bulk_create)\(", text_of[name])}
                    grew = True
                    while grew:
                        grew = False
                        for name in methods:
                            if name not in writes and not locked(name) and any(
                                    re.search(rf"\bself\.{callee}\(", text_of[name]) for callee in writes):
                                writes.add(name)
                                grew = True
                    for fn in methods.values():
                        # Every public step, whatever it is called: a list of verbs let commit() by.
                        # A private helper is asked through the steps that call it.
                        if fn.name.startswith("_") or self.NOT_A_STEP.match(fn.name):
                            continue
                        decorators = {ast.unparse(d.func if isinstance(d, ast.Call) else d) for d in fn.decorator_list}
                        if decorators & {"property", "classmethod", "staticmethod"}:
                            continue
                        # Decides (refuses on what it read) and writes: a step that only adds a
                        # line decides nothing, and the line's own save guards it.
                        if fn.name not in writes or "raise " not in text_of[fn.name]:
                            continue
                        key = f"{label}.{cls.name}.{fn.name}"
                        if key in self.SERIALISED_ELSEWHERE:
                            exempted.add(key)
                            continue
                        findings.append((
                            "unserialised state change",
                            f"{key} ({path.name}:{fn.lineno}) decides and writes with no row lock — two "
                            "presses of the same button both go. @serialised it, lock_rows, or say why not.",
                        ))
        # And a reason outlives nothing: an exemption for a step no longer found is taken off the list.
        findings += [("stale exemption", f"{key} is exempted from the row lock but is no longer a step that needs one.")
                     for key in sorted(set(self.SERIALISED_ELSEWHERE) - exempted)
                     if key.split(".")[0] in labels]
        return findings

    # Fields the API deliberately does not take, with the reason. Anything
    # else a model lets a person set and a serializer leaves out is dropped
    # by DRF without a word.
    SET_BY_THE_SYSTEM = {
        "inventory.Item.template": "variants are generated from their template",
        "manufacturing.FabricRoll.station": "the station that weighed it says so",
        "manufacturing.FabricRoll.weighed_by": "the operator's PIN at the station",
        "manufacturing.FabricRoll.weighed_at": "the station's clock",
        "manufacturing.FabricRoll.woven_by": "the weaver's PIN at the station",
        "manufacturing.FabricRoll.shift": "derived from the moment it was weighed",
        "manufacturing.FabricRoll.shift_date": "derived from the moment it was weighed",
        "manufacturing.FabricRoll.core_type": "the station's tare, chosen there",
        "manufacturing.FabricRoll.weight_source": "the station records how it weighed",
        "manufacturing.FabricRoll.approved_by": "a supervisor's PIN at the station",
        "manufacturing.FabricRoll.override_reason": "given with that PIN at the station",
        "manufacturing.FabricRoll.override_note": "given with that PIN at the station",
        "purchasing.BillLine.debits_line": "set by the debit note that corrects it",
        "purchasing.GoodsReceiptLine.reverses_line": "set by the return",
        "sales.DeliveryLine.reverses_line": "set by the return",
        "purchasing.PurchaseOrderLine.requisition_line": "set when a requisition is ordered",
        "purchasing.PurchaseOrderLine.sales_order_line": "set by drop-shipping a sale",
        "purchasing.PurchaseOrderLine.blanket_line": "set when a blanket order is called off",
        "core.SavedFilter.user": "a kept view is its keeper's: whoever is signed in",
        "core.Notification.user": "whoever notify() tells: the system writes a notification, its person reads it",
    }

    def unsettable_fields(self, labels):
        """
        A field a person may set on the model that the API drops.

        DRF ignores a field its serializer does not list, without a word.
        A leave request made over the API never named its allowance, and
        nobody's balance went down; a receipt could not name the lot it
        took in. Found by review, 26 models at once.
        """
        from django.urls import get_resolver

        serializers = {}

        def walk(patterns):
            for pattern in patterns:
                if hasattr(pattern, "url_patterns"):
                    walk(pattern.url_patterns)
                    continue
                view = getattr(pattern.callback, "cls", None)
                actions = getattr(pattern.callback, "actions", None) or {}
                serializer = getattr(view, "serializer_class", None) if view else None
                if serializer is not None and "post" in actions:
                    serializers[serializer] = True

        walk(get_resolver().url_patterns)
        findings = []
        skip = {"id", "created_at", "updated_at", "created_by", "updated_by"}
        for serializer in serializers:
            model = getattr(getattr(serializer, "Meta", None), "model", None)
            if model is None or model._meta.app_label not in labels:
                continue
            declared = set(serializer().fields)
            for field in model._meta.fields:
                key = f"{model._meta.label}.{field.name}"
                if (field.editable and not field.primary_key and field.name not in skip
                        and field.name not in declared and key not in self.SET_BY_THE_SYSTEM):
                    findings.append((
                        "unsettable field",
                        f"{key} can be set on the model but {serializer.__name__} drops it "
                        "without a word.",
                    ))
        return findings

    WRITES = {"post", "put", "patch", "delete"}

    def undeclared_actions(self, labels, viewsets=None):
        """
        An @action that writes, on a viewset ModelPermissions guards, that
        its action_permission_map does not name.

        DRF maps every POST to add_<model>. Fifteen actions on one record
        named nothing and so took only that: the Inspector voided the
        calibration that had put their own inspection in doubt, and anyone
        who could ask for leave cancelled anyone's. Unnamed, an action now
        takes change_<model> (core.permissions); this asks its author to
        say which, as a decision usually has a right of its own.
        """
        from apps.core.permissions import ModelPermissions

        findings = []
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            queryset = getattr(view, "queryset", None)
            if queryset is None or queryset.model._meta.app_label not in labels:
                continue
            if not any(isinstance(cls, type) and issubclass(cls, ModelPermissions)
                       for cls in getattr(view, "permission_classes", ())):
                continue
            declared = getattr(view, "action_permission_map", {})
            for extra in view.get_extra_actions():
                writes = {method for method in extra.mapping if method in self.WRITES}
                named = declared.get(extra.__name__)
                if isinstance(named, dict):
                    writes -= {method.lower() for method, permission in named.items() if permission}
                elif named:
                    writes = set()
                if writes:
                    findings.append((
                        "action without a declared permission",
                        f"{view.__module__}.{view.__name__}.{extra.__name__} writes ({', '.join(sorted(writes))}) "
                        "and action_permission_map names no permission for it: say which.",
                    ))
        return findings

    # A write that replaces the mixin's own on purpose, with the reason. An
    # entry the check no longer needs is reported as stale.
    WRITES_AROUND_THE_MIXIN_ON_PURPOSE = {
        "core.NewPartyViewSet.create": "a party and its sections in one transaction of its own, each stamped, the "
                                        "party validated behind the numbering row (O629)",
        "core.PartyViewSet.perform_create": "make_party() is its own transaction and stamps the party and its role",
        "core.UserViewSet.perform_destroy": "refuses every delete and writes nothing: a login is deactivated",
        "manufacturing.BomChangeOrderViewSet.create": "raise_change() is its own transaction and stamps created_by",
        "sales.PriceVariationBillViewSet.create": "bill_variation() is its own transaction; it stamps created_by from by= (O202)",
        "manufacturing.CostSheetViewSet.create": "quoting.cost() is its own transaction; it stamps created_by from by= (O202)",
        "manufacturing.TestCertificateViewSet.create": "certificates.issue() is its own transaction, asks behind the "
                                                       "shipment's lock (O627) and stamps created_by from by= (O202)",
    }
    MIXIN_WRITES = ("create", "update", "destroy", "perform_create", "perform_update", "perform_destroy")

    def list_method_fields_undeclared(self, labels, serializers=None):
        """
        A method field whose getter plainly returns a list (a list or list comprehension, list(...), sorted(...))
        that its serializer does not name in Meta.read_back_lists (O587): sent, the shared base would drop it
        without a word. A getter returning a list through a call cannot be read here: those found by reading
        the demo plant's records are named, and a test pins them (apps/core/tests_permissions.py).
        """
        import ast
        import inspect
        import textwrap

        from rest_framework.serializers import SerializerMethodField

        from apps.core.api import ModelSerializer

        def every(cls):
            for sub in cls.__subclasses__():
                yield sub
                yield from every(sub)

        def returns_a_list(function):
            try:
                tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
            except (OSError, TypeError, SyntaxError):
                return False
            return any(isinstance(node, ast.Return) and (
                isinstance(node.value, (ast.List, ast.ListComp)) or (
                    isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") in ("list", "sorted")))
                for node in ast.walk(tree))

        scanned = serializers is None
        if scanned:
            self._routed_viewsets()
            serializers = set(every(ModelSerializer))
        findings = []
        for cls in sorted(serializers, key=lambda each: (each.__module__, each.__name__)):
            parts = cls.__module__.split(".")
            if parts[0] != "apps" or len(parts) < 2 or parts[1] not in labels:
                continue
            if scanned and any(part.startswith("tests") for part in parts):
                continue
            named = set(getattr(getattr(cls, "Meta", None), "read_back_lists", ()))
            for name, field in getattr(cls, "_declared_fields", {}).items():
                if not isinstance(field, SerializerMethodField) or name in named:
                    continue
                getter = getattr(cls, field.method_name or f"get_{name}", None)
                if getter is not None and returns_a_list(getter):
                    findings.append((
                        "list method field undeclared",
                        f"{cls.__module__}.{cls.__name__}.{name} returns a list and is not in Meta.read_back_lists: "
                        "sent, it is dropped without a word. Name it there.",
                    ))
        return findings

    def serializers_off_the_shared_base(self, labels, serializers=None):
        """
        A ModelSerializer of ours not written on apps.core.api.ModelSerializer (O565), and a plain Serializer not
        written on apps.core.api.Serializer (O573).

        DRF drops a read-only field it is sent without a word: a quotation posted with its lines was made with
        none, 201. It drops a key it has no field for the same way: a follow-up sent `asigned_to` was planned for
        nobody. The shared bases refuse both beside the other errors; a serializer on DRF's own base drops them
        again. Read from every serializer the routes import, by the app its module is in. A plain Serializer
        named a mixin is mixed into ModelSerializers, which are on the base already, and is given no body itself.
        """
        from rest_framework.serializers import ListSerializer
        from rest_framework.serializers import ModelSerializer as DrfModelSerializer
        from rest_framework.serializers import Serializer as DrfSerializer

        from apps.core.api import ModelSerializer, RefusesWhatItWouldDrop

        def every(cls):
            for sub in cls.__subclasses__():
                yield sub
                yield from every(sub)

        scanned = serializers is None
        if scanned:
            self._routed_viewsets()  # imports every module a route reaches, and the serializers with them
            serializers = {cls for cls in every(DrfSerializer)
                           if not issubclass(cls, ListSerializer) and not cls.__name__.endswith("Mixin")}
        findings = []
        for cls in sorted(serializers, key=lambda each: (each.__module__, each.__name__)):
            parts = cls.__module__.split(".")
            if parts[0] != "apps" or len(parts) < 2 or parts[1] not in labels:
                continue
            if scanned and any(part.startswith("tests") for part in parts):
                continue
            if issubclass(cls, DrfModelSerializer) and not issubclass(cls, ModelSerializer):
                findings.append((
                    "serializer off the shared base",
                    f"{cls.__module__}.{cls.__name__} is written on DRF's ModelSerializer, which drops a read-only "
                    "list it is sent without a word: write it on apps.core.api.ModelSerializer.",
                ))
            elif not issubclass(cls, (DrfModelSerializer, RefusesWhatItWouldDrop)):
                findings.append((
                    "serializer off the shared base",
                    f"{cls.__module__}.{cls.__name__} is written on DRF's Serializer, which drops a key it has no "
                    "field for without a word: write it on apps.core.api.Serializer.",
                ))
        return findings

    def writes_around_the_mixin(self, labels, viewsets=None):
        """
        A write on a viewset that keeps history that replaces the mixin's own
        (AuditableViewSetMixin) without calling it.

        The mixin holds a write in one transaction and stamps who made or
        changed the record. Ten viewsets replaced perform_create() to word
        a refusal the exception handler words already, and so wrote outside
        any transaction (a job-work loss locked its period there: a 500 on
        PostgreSQL, nothing on SQLite) and left created_by blank.
        """
        import inspect

        from apps.core.audit import AuditableViewSetMixin

        findings, seen = [], set()
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            queryset = getattr(view, "queryset", None)
            if queryset is None:
                continue
            # A viewset of a model that is not ours (auth.User's logins) is ours by its module: read by the
            # model's app alone, UserViewSet wrote around the mixin unseen (O197).
            app = queryset.model._meta.app_label
            if app not in labels and view.__module__.startswith("apps."):
                app = view.__module__.split(".")[1]
            if app not in labels:
                continue
            if not issubclass(view, AuditableViewSetMixin):
                continue
            mro = view.__mro__
            below = mro[:mro.index(AuditableViewSetMixin)]
            for name in self.MIXIN_WRITES:
                owner = next((cls for cls in below if name in vars(cls)), None)
                if owner is None:
                    continue
                key = f"{owner.__module__.split('.')[1]}.{owner.__name__}.{name}"
                if key in seen:
                    continue
                seen.add(key)
                if "super()." in inspect.getsource(vars(owner)[name]):
                    continue
                if key in self.WRITES_AROUND_THE_MIXIN_ON_PURPOSE:
                    continue
                findings.append((
                    "write around the history mixin",
                    f"{key} replaces AuditableViewSetMixin.{name} without calling it: no transaction and "
                    "no created_by/updated_by. Call super(); a model refusal is worded by the exception handler.",
                ))
        if viewsets is None:
            # Only the apps read can show an exemption stale: a run naming gst reported core's and manufacturing's
            # five as no longer replacing the write, each still replacing it on purpose (O901).
            for key in sorted(key for key in set(self.WRITES_AROUND_THE_MIXIN_ON_PURPOSE) - seen
                              if key.split(".")[0] in labels):
                findings.append(("stale exemption",
                                 f"WRITES_AROUND_THE_MIXIN_ON_PURPOSE names {key}, which no longer replaces the mixin's write"))
        return findings

    # Read unscoped on purpose or reported to the module that owns it, with
    # the reason. An entry the check no longer needs is reported as stale.
    UNSCOPED_PARTY_READS_REPORTED = {}
    SCOPE_WORDS = ("scoped(", "carried_by(", "for_rep(", "rep_limit(")
    # PortalScopedMixin (apps/portal/api.py): a customer's person reads their own party's records and no other's.
    SCOPE_MIXINS = ("CustomerScopedMixin", "OwnedMixin", "PortalScopedMixin")

    def unscoped_party_reads(self, labels, viewsets=None, readers=None):
        """
        A viewset that reads a model naming a party (a foreign key to
        core.Party) which the Sales Rep may view, with no party scope in
        its queryset.

        A rep sees their own customers and nobody else's, and the rule
        held only where someone remembered it: a rep read another rep's
        customer's PAN in the party tax profiles, and the notes, files and
        history hung on one, which ask the same queryset. `readers` is the
        rep's permissions (setup_roles' Sales Rep).
        """
        from apps.core.models import Party

        if readers is None:
            from apps.core.management.commands.setup_roles import ROLES

            readers = set(ROLES["Sales Rep"])
        findings, seen = [], set()
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            queryset = getattr(view, "queryset", None)
            if queryset is None or not (hasattr(view, "list") or hasattr(view, "retrieve")):
                continue
            meta = queryset.model._meta
            if meta.app_label not in labels or f"{meta.app_label}.view_{meta.model_name}" not in readers:
                continue
            if not any(field.is_relation and field.related_model is Party for field in meta.fields):
                continue
            key = f"{view.__module__.split('.')[1]}.{view.__name__}"
            if self._scoped_view(view):
                continue
            seen.add(key)
            if key in self.UNSCOPED_PARTY_READS_REPORTED:
                continue
            findings.append((
                "party read past the rep scope",
                f"{key} serves {meta.label}, which names a party and which a rep may view, with no party scope "
                "in its queryset (apps/core/scoping.py scoped()).",
            ))
        if viewsets is None:
            for key in sorted(key for key in set(self.UNSCOPED_PARTY_READS_REPORTED) - seen
                              if key.split(".")[0] in labels):
                findings.append(("stale exemption", f"{key} is scoped now, or gone: take it off the list."))
        return findings

    def bodies_read_past_the_object_parser(self, labels, viewsets=None):
        """
        A view that reads its body as an object (request.data.get, [...],
        or request.data handed on) while a JSON parser of its own lets a
        list or a bare value through: the 500 of O191. Every action reads
        request.data.get; the default parser (apps.core.api.ObjectJSONParser)
        is what makes that safe, so a view naming other parsers must keep it.
        """
        import inspect

        from apps.core.api import ObjectJSONParser

        findings = []
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            if view.__module__.split(".")[0] != "apps" or view.__module__.split(".")[1] not in labels:
                continue
            past = [parser.__name__ for parser in getattr(view, "parser_classes", ())
                    if "json" in getattr(parser, "media_type", "") and not issubclass(parser, ObjectJSONParser)]
            if not past:
                continue
            code = "\n".join(inspect.getsource(member) for cls in view.__mro__ if cls.__module__.startswith("apps.")
                             for member in vars(cls).values() if inspect.isfunction(member))
            if "request.data" not in code:
                continue
            findings.append((
                "body read past the object parser",
                f"{view.__module__.split('.')[1]}.{view.__name__} reads request.data and parses JSON with "
                f"{', '.join(past)}, which hands it a list or a bare value: request.data.get answers 500. "
                "Keep apps.core.api.ObjectJSONParser among its parser_classes.",
            ))
        return findings

    def creates_reading_the_body_by_hand(self, labels, viewsets=None):
        """
        A create that reads request.data itself without apps.core.api.takes_only, and hands it to no
        serializer: it reads the keys it knows and drops any other without a word (O574, O577). A self-invoice
        sent `issued_on` was dated today and refused as late; a payment voucher sent a `date` was made, the date
        lost. Its mirror over actions is actions_reading_the_body_by_hand (O579).
        """
        import inspect

        findings, seen = [], set()
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            if view.__module__.split(".")[0] != "apps" or view.__module__.split(".")[1] not in labels:
                continue
            owner = next((cls for cls in view.__mro__ if "create" in vars(cls)), None)
            if owner is None or not owner.__module__.startswith("apps.") or owner in seen:
                continue
            seen.add(owner)
            # The mixin's own create() (RowHeldViewSetMixin, O625) is a descriptor that reads no body, as its
            # update() and destroy() are: what the neighbouring checks pass over (inspect.isfunction).
            if not inspect.isfunction(inspect.unwrap(vars(owner)["create"])):
                continue
            source = inspect.getsource(vars(owner)["create"])
            if "request.data" not in source or "takes_only(" in source or "data=request.data" in source:
                continue
            findings.append((
                "create reading its body by hand",
                f"{owner.__module__.split('.')[1]}.{owner.__name__}.create reads request.data itself and drops a "
                "key it does not read without a word. Name every key it takes with apps.core.api.takes_only "
                "before reading one, or read the body through a serializer.",
            ))
        return findings

    def actions_reading_the_body_by_hand(self, labels, viewsets=None):
        """
        The mirror of creates_reading_the_body_by_hand over a viewset's actions (O579): an action answering a
        write that reads request.data itself, without apps.core.api.takes_only and with no serializer, drops a
        key it does not read without a word. 245 did when it was written; each names its keys now, and a new
        one is reported. A GET action reads its query, not a body.
        """
        import inspect

        findings, seen, reads = [], set(), _BodyReads()
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            if view.__module__.split(".")[0] != "apps" or view.__module__.split(".")[1] not in labels:
                continue
            for name in dir(view):
                function = getattr(view, name, None)
                if not hasattr(function, "mapping") or set(function.mapping) <= {"get"}:
                    continue
                owner = next((cls for cls in view.__mro__ if name in vars(cls)), None)
                if owner is None or not owner.__module__.startswith("apps.") or (owner, name) in seen:
                    continue
                seen.add((owner, name))
                # Unwrapped: an action under @transaction.atomic is the decorator's frame until it is.
                source = inspect.getsource(inspect.unwrap(vars(owner)[name]))
                if "takes_only(" in source or "data=request.data" in source:
                    continue
                # Read in the action, or in a helper it hands the request to (self._role(request), _date(request,
                # "on_date")): granting a role and putting an asset in service escaped the check that way.
                read = reads.keys(vars(owner)[name], view, set(), {"request"})
                if "request.data" not in source and not read:
                    continue
                findings.append((
                    "action reading its body by hand",
                    f"{owner.__module__.split('.')[1]}.{owner.__name__}.{name} reads "
                    f"{', '.join(sorted(read)) if read else 'request.data'} itself and drops a key it does not read "
                    "without a word. Name every key it takes with apps.core.api.takes_only before reading one, or "
                    "read the body through a serializer.",
                ))
        return findings

    def takes_only_short_of_its_reads(self, labels, viewsets=None):
        """
        An action's takes_only against the keys it reads (O579): a key read and not named is refused whenever it
        is sent, so the action can never be given it. The four weighing actions read `core` in _core_in_use and
        the old-supply notes `memo`, `on_date` and `old_value` in from_request; none was named, and the station
        could weigh no roll until the suite sent one. The reads are followed through the helpers the body or the
        request is handed to (_BodyReads); a list built at run time is the dynamic confirms', and not checked.
        """
        findings, seen, reads = [], set(), _BodyReads()
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            if view.__module__.split(".")[0] != "apps" or view.__module__.split(".")[1] not in labels:
                continue
            for name in dir(view):
                function = getattr(view, name, None)
                if not hasattr(function, "mapping") or set(function.mapping) <= {"get"}:
                    continue
                owner = next((cls for cls in view.__mro__ if name in vars(cls)), None)
                if owner is None or not owner.__module__.startswith("apps.") or (owner, name) in seen:
                    continue
                seen.add((owner, name))
                named = _takes_only_list(_function_tree(vars(owner)[name]))
                if named is None:
                    continue
                unnamed = reads.keys(vars(owner)[name], view, set(), {"request"}) - named
                if unnamed:
                    findings.append((
                        "takes_only short of its reads",
                        f"{owner.__module__.split('.')[1]}.{owner.__name__}.{name} reads "
                        f"{', '.join(sorted(unnamed))} from its body and its takes_only does not name "
                        f"{'it' if len(unnamed) == 1 else 'them'}: each is refused whenever it is sent. Name it.",
                    ))
        return findings

    # A view's own write, by the action whose names (body_beside_its_serializer) it is read under.
    WRITES_BESIDE = {"create": ("create",), "perform_create": ("create",),
                     "update": ("update", "partial_update"), "partial_update": ("partial_update",),
                     "perform_update": ("update", "partial_update")}

    def body_read_beside_its_serializer(self, labels, viewsets=None):
        """
        A key read from a body that a serializer is also given, and not named where it is read (O573).

        The shared serializer bases refuse a key that is no field of theirs, so a key the view reads itself beside
        the serializer is named, or it is refused whenever it is sent: on the viewset, body_beside_its_serializer,
        by the action reading it (a new party's `role` in perform_create), or in the context of a serializer an
        action makes itself, body_beside (a coating's `lamination_gsm`). A name listed for an action that does not
        read it is reported too, though another action reads it: it takes a key nothing reads, which is the drop
        the rule is there to refuse. The reads are followed
        through helpers as for takes_only (_BodyReads).
        """
        findings, seen, reads = [], set(), _BodyReads()
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            if view.__module__.split(".")[0] != "apps" or view.__module__.split(".")[1] not in labels:
                continue
            where = f"{view.__module__.split('.')[1]}.{view.__name__}"
            named = getattr(view, "body_beside_its_serializer", {})
            fields = self._fields_of(getattr(view, "serializer_class", None))
            read_by = {}  # each action's reads beside the serializer, for a name listed and not read by it
            for method, actions in self.WRITES_BESIDE.items():
                owner = next((cls for cls in view.__mro__ if method in vars(cls)), None)
                if owner is None or not owner.__module__.startswith("apps.") or fields is None:
                    continue
                function = vars(owner)[method]
                if not inspect.isfunction(inspect.unwrap(function)):
                    continue
                if "takes_only(" in inspect.getsource(inspect.unwrap(function)):
                    continue  # read by hand, and named there (creates_reading_the_body_by_hand)
                read = reads.keys(function, view, set(), {"request", "self.request"}) - fields
                for action in actions:
                    read_by.setdefault(action, set()).update(read)
                    unnamed = read - set(named.get(action, ()))
                    if unnamed:
                        findings.append((
                            "body read beside its serializer",
                            f"{where}.{method} reads {', '.join(sorted(unnamed))} from the body its serializer is "
                            f"given, and its body_beside_its_serializer does not name it for {action}: the "
                            "serializer refuses it whenever it is sent. Name it there.",
                        ))
            for action in sorted(named):
                # Per action: a name read on create and listed for update too is taken and dropped on a change.
                stale = set(named[action]) - read_by.get(action, set())
                if stale:
                    findings.append((
                        "body read beside its serializer",
                        f"{where}.body_beside_its_serializer names {', '.join(sorted(stale))} for {action}, which "
                        f"its {action} does not read: a key taken and read by nothing is dropped without a word. "
                        "Take it off.",
                    ))
            for name in dir(view):
                function = getattr(view, name, None)
                # An action answering a write, or a plain ViewSet's own create or change (a follow-up's).
                if name not in self.WRITES_BESIDE and (not hasattr(function, "mapping")
                                                       or set(function.mapping) <= {"get"}):
                    continue
                owner = next((cls for cls in view.__mro__ if name in vars(cls)), None)
                if owner is None or not owner.__module__.startswith("apps.") or (owner, name) in seen:
                    continue
                if not inspect.isfunction(inspect.unwrap(vars(owner)[name])):
                    continue
                seen.add((owner, name))
                findings += self._read_beside_made_serializers(vars(owner)[name], view, f"{where}.{name}", reads)
        return findings

    def _read_beside_made_serializers(self, function, view, where, reads):
        """An action making a serializer with data=request.data, against the keys it reads beside it."""
        tree = _function_tree(function)
        made = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            given = next((keyword.value for keyword in node.keywords if keyword.arg == "data"), None)
            if not (isinstance(given, ast.Attribute) and given.attr == "data"
                    and getattr(given.value, "id", None) == "request"):
                continue
            cls = _BodyReads._resolved(node.func, inspect.unwrap(function), view, {})
            fields = self._fields_of(cls)
            if fields is None:
                continue
            beside = set()
            for keyword in node.keywords:
                if keyword.arg == "context" and isinstance(keyword.value, ast.Dict):
                    for key, value in zip(keyword.value.keys, keyword.value.values):
                        if getattr(key, "value", None) == "body_beside" and isinstance(value, (ast.Tuple, ast.List)):
                            beside |= {each.value for each in value.elts if isinstance(each, ast.Constant)}
            made.append((cls, fields, beside))
        if not made or "takes_only(" in inspect.getsource(inspect.unwrap(function)):
            return []
        read = reads.keys(function, view, set(), {"request"})
        findings = []
        for cls, fields, beside in made:
            unnamed = read - fields - beside
            if unnamed:
                findings.append((
                    "body read beside its serializer",
                    f"{where} reads {', '.join(sorted(unnamed))} beside {cls.__name__}, which it gives the same body "
                    "and which refuses it whenever it is sent. Name it in that serializer's body_beside.",
                ))
            if beside - read:
                findings.append((
                    "body read beside its serializer",
                    f"{where} names {', '.join(sorted(beside - read))} in {cls.__name__}'s body_beside and reads it "
                    "nowhere: a key taken and read by nothing is dropped without a word. Take it off.",
                ))
        return findings

    @staticmethod
    def _fields_of(cls):
        """A serializer class's field names, or None for anything that is not one of ours."""
        from apps.core.api import RefusesWhatItWouldDrop

        if not (inspect.isclass(cls) and issubclass(cls, RefusesWhatItWouldDrop)):
            return None
        try:
            return set(cls(context={}).fields)
        except Exception:  # a serializer whose fields need a request to be built: left to the tests
            return None

    def actions_named_after_a_verb(self, labels, viewsets=None):
        """
        A viewset with an action named after an HTTP method (post, put,
        patch, delete) that does not take AuditableViewSetMixin's dispatch:
        DRF answers that method on every route not mapping it with the
        action (review F6: POST to a GET-only report, a 500; POST to a
        document's address, posted past its action's permission).
        """
        from apps.core.audit import AuditableViewSetMixin

        findings = []
        for view in self._routed_viewsets() if viewsets is None else viewsets:
            if view.__module__.split(".")[0] != "apps" or view.__module__.split(".")[1] not in labels:
                continue
            verbs = [verb for verb in ("post", "put", "patch", "delete")
                     if hasattr(getattr(view, verb, None), "mapping")]
            if verbs and not issubclass(view, AuditableViewSetMixin):
                findings.append((
                    "action named after a method",
                    f"{view.__module__.split('.')[1]}.{view.__name__} has an action named {', '.join(verbs)}, and "
                    "without AuditableViewSetMixin's dispatch a route not mapping that method runs it.",
                ))
        return findings

    def _scoped_view(self, view):
        if any(cls.__name__ in self.SCOPE_MIXINS for cls in view.__mro__):
            return True
        for cls in view.__mro__:
            if "get_queryset" in cls.__dict__:
                source = inspect.getsource(cls.__dict__["get_queryset"])
                return any(word in source for word in self.SCOPE_WORDS)
        return False

    @staticmethod
    def _routed_viewsets():
        from django.urls import get_resolver

        found = []

        def walk(patterns):
            for pattern in patterns:
                if hasattr(pattern, "url_patterns"):
                    walk(pattern.url_patterns)
                    continue
                view = getattr(pattern.callback, "cls", None)
                if view is not None and hasattr(view, "get_extra_actions") and view not in found:
                    found.append(view)

        walk(get_resolver().url_patterns)
        return found

    # What reads a shelf to decide on it, and what holds the shelf.
    SHELF_READS = {"on_hand_at", "available_at", "reserved_at", "check_available", "cost_of_removing"}
    SHELF_LOCKS = {"lock_position", "lock_positions"}
    # Reads made before the lock on purpose, with the reason.
    READ_BEFORE_LOCK_ON_PURPOSE = {}

    def shelf_read_before_lock(self, labels, sources):
        """
        A function that holds a shelf and read it first.

        The lock is taken so two documents cannot both read the same
        shelf, decide, and write; a read before it decides on what the
        other may already be changing. A delivery checked what was on hand
        and free and only then held the shelf, its comment saying it held
        it before anything read: two orders each shipped the last ten.
        Asked of each function that takes the lock, by where its first
        read and its first lock are. A call to a function of the same module
        that reads or locks the shelf counts as a read or a lock where it is
        called, however deep (O40): split in two, a function that read the
        shelf and then called its own helper to hold it went unreported.
        A call into another module counts too where the text says which
        function it means (O259; _call_graph): `from x import f`, `x.f()`,
        `Cls.m()` on an imported class. `self.m()` and `obj.m()` are not
        resolved, and are followed by name inside their own module only, as
        before: which `post` an `adjustment.post()` means is not guessed.
        """
        functions, calls = self._call_graph(labels, sources)
        reading = self._followed(functions, calls, self.SHELF_READS)
        locking = self._followed(functions, calls, self.SHELF_LOCKS)
        local_reading, local_locking = {}, {}
        for marked, local in ((reading, local_reading), (locking, local_locking)):
            for module, qualified in marked:
                local.setdefault(module, set()).add(qualified.rsplit(".", 1)[-1])
        findings = []
        for key, (label, path, _module, _fn, qualified) in sorted(functions.items(), key=lambda item: (
                item[1][0], str(item[1][1]), item[1][3].lineno)):
            reads, locks = [], []
            for call in calls[key]:
                # Its own lock first where a callee does both: the callee is asked on its own.
                if self._means(key, call, self.SHELF_LOCKS, locking, local_locking):
                    locks.append(call[1])
                elif self._means(key, call, self.SHELF_READS, reading, local_reading):
                    reads.append(call[1])
            where = f"{label}/{path.name}:{qualified}"
            if reads and locks and min(reads) < min(locks) and where not in self.READ_BEFORE_LOCK_ON_PURPOSE:
                findings.append((
                    "shelf read before its lock",
                    f"{where} reads the shelf at line {min(reads)} and holds it only at line "
                    f"{min(locks)}; two at once both decide on what they read. Lock first.",
                ))
        return findings

    # Where the release question is answered: apps/quality/release.py.
    RELEASE_GATE = ("quality", "release.py")
    VERDICT_RANKED = re.compile(r"""order_by\(\s*['"]-inspected_on['"]""")
    ISSUES_ONLY_UNLESS_BACKFLUSHED = re.compile(r"\bnot\s+[\w.]+\.backflush\b")
    # The gate's questions, and the place each takes the warehouse positionally (None: by name only).
    GATE_ASKS = {"check_released": None, "why_held": 2, "lot_held": 2, "may_be_drawn": 2}

    def _asked_without_the_warehouse(self, call):
        name = getattr(call.func, "attr", getattr(call.func, "id", ""))
        if name not in self.GATE_ASKS:
            return False
        for keyword in call.keywords:
            if keyword.arg == "warehouse" or keyword.arg is None:
                return isinstance(keyword.value, ast.Constant) and keyword.value.value is None
        place = self.GATE_ASKS[name]
        return place is None or len(call.args) <= place or (
            isinstance(call.args[place], ast.Constant) and call.args[place].value is None)

    def release_past_the_gate(self, labels, sources):
        """
        A batch let into a run, or counted as usable, without the release gate.

        A held lot reached production by several doors, each answering
        for itself: planning worked "usable" out of today's plan and the
        verdict, so a rejected drum was cover again once its plan was
        retired; a tape load and a roll mount asked only through the issue
        they make, which a backflushed run does not, so a rejected doff
        went onto a loom. The gate (`check_released`, `why_held`,
        `may_be_drawn`) is the one answer; asked of each function:

        - one that reads both today's plan (`plan_for`) and a verdict
          (`release_status`) outside the gate is deciding release itself;
        - one that issues only when the run does not backflush, and never
          asks `check_released`, lets the backflushed run past;
        - one that picks a batch's standing inspection by its own ranking
          (`order_by("-inspected_on", ...)`) rather than `latest_inspection`:
          ranked by id, a rejection drafted first and posted after the day's
          pass stood unheard and the lot read released (O145).
        - one that asks the gate (`check_released`, `why_held`, `lot_held`)
          without the warehouse it draws from cannot see a quarantine bay:
          frames went to a subcontractor out of the inspection bay, and its
          bundles could be baled (O147).
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                gate = (label, path.name) == self.RELEASE_GATE
                tree = ast.parse(text)
                nested = {id(inner) for outer in ast.walk(tree)
                          if isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef))
                          for inner in ast.walk(outer)
                          if inner is not outer and isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef))}
                for fn in ast.walk(tree):
                    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or id(fn) in nested:
                        continue
                    body = ast.unparse(fn)
                    key = f"{label}/{path.name}:{fn.lineno} {fn.name}()"
                    if not gate and "plan_for(" in body and "release_status(" in body:
                        findings.append((
                            "release decided outside the gate",
                            f"{key} reads today's plan and a batch's verdict and decides from them; "
                            "ask the gate (apps.quality.release.why_held / may_be_drawn), which "
                            "holds a rejected batch whatever the plan says today.",
                        ))
                    if not gate and self.VERDICT_RANKED.search(body):
                        findings.append((
                            "verdict ranked outside the gate",
                            f"{key} picks a batch's standing inspection by its own order; ask "
                            "apps.quality.release.latest_inspection(), which ranks two verdicts of "
                            "one day by when each was posted.",
                        ))
                    if not gate:
                        for call in ast.walk(fn):
                            if isinstance(call, ast.Call) and self._asked_without_the_warehouse(call):
                                findings.append((
                                    "release asked without the warehouse",
                                    f"{key} asks the gate at line {call.lineno} without the warehouse "
                                    "the batch leaves; a quarantine bay's goods go out unasked. Pass "
                                    "warehouse= (plan_issue does, for whatever it plans).",
                                ))
                    if self.ISSUES_ONLY_UNLESS_BACKFLUSHED.search(body) and "check_released(" not in body:
                        findings.append((
                            "release asked only by the issue",
                            f"{key} issues only when the run does not backflush and never asks "
                            "check_released(): on a backflushed run a held batch goes in unasked.",
                        ))
        return findings

    # Who may still ask for a cost per unit, and why: a whole file, or "file:function" (O40: the whole of
    # inventory/models.py was allowed for the one Item method that hands the rate on).
    PER_UNIT_RATE_ALLOWED = {
        "inventory/costing.py": "where the rate is defined",
        "inventory/models.py:Item.average_cost": "the average across warehouses, for a margin check: nothing is booked",
        "manufacturing/bom.py": "a planned cost: nothing is booked or moved at it",
        "manufacturing/costing.py:against_actual": "a report of standard against actual: nothing is booked",
        "inventory/adjustments.py:StockAdjustmentLine.post": "a gain priced at the shelf's average: stock coming in, not a withdrawal",
    }
    PER_UNIT_RATES = ("unit_cost_for", "average_cost_at")

    # Doors that take a named batch off and are asked the promise elsewhere, with why.
    PROMISE_ASKED_ELSEWHERE = {
        "inventory/costing.py:unit_cost_for": "the costing helper itself; its callers ask",
        "inventory/models.py:Item.cost_of_removing": "the costing helper itself; its callers ask",
        "inventory/adjustments.py:StockAdjustmentLine.priced": "prices a line, drawing nothing: post() asks the "
                                                                "promise before it, and the approval's estimate "
                                                                "(would_book, g105) moves nothing",
        "manufacturing/orders.py:MaterialIssueLine.post": "MaterialIssue.post asks it, its run the holder",
        "sales/models.py:Delivery.post": "its batches come from plan_issue, which asks the promise (O340)",
        "inventory/models.py:StockMovement._settle_money": "settles the money of a movement its door has already "
                                                           "decided to write, inside StockMovement.save; the doors ask (O326)",
    }

    def named_draws_past_the_promise(self, labels, sources):
        """
        A door that takes a named batch off the shelf and never asks what is
        promised (O276). Only the material issue asked, so tape on a
        backflushed run's creels was re-batched away and the run's roll had
        nothing to draw.

        Read from the code's structure (review item 5), each removal on its
        own: a removal is cost_of_removing() given a batch (by keyword or in
        its place), or a StockMovement created with a batch and a negative
        quantity; each needs refuse_drawing_what_is_promised() asked of the
        same batch earlier in the same function. The name in a comment, a
        second removal of another batch beside an asked one, and a movement
        written directly were all passed by the words alone.
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                key = f"{label}/{path.name}"
                tree = ast.parse(text)
                qualified = self._qualified(tree)
                functions = [fn for fn in ast.walk(tree) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))]
                for fn in functions:
                    where = f"{key}:{qualified[fn]}"
                    if where in self.PROMISE_ASKED_ELSEWHERE:
                        continue
                    own = [node for node in ast.walk(fn) if isinstance(node, ast.Call)
                           and min((f for f in functions if f.lineno <= node.lineno <= f.end_lineno),
                                   key=lambda f: f.end_lineno - f.lineno, default=None) is fn]
                    asked = [(node.lineno, ast.dump(lot)) for node in own
                             if self._called(node) == "refuse_drawing_what_is_promised"
                             and (lot := self._argument(node, "lot", 0)) is not None]
                    for node in own:
                        lot = self._batch_removed(node)
                        if lot is None:
                            continue
                        if any(line <= node.lineno and dump == ast.dump(lot) for line, dump in asked):
                            continue
                        findings.append((
                            "named draw past the promise",
                            f"{where}:{node.lineno} takes {ast.unparse(lot)} off without asking "
                            "refuse_drawing_what_is_promised() of it first: a batch on a backflushed run's "
                            "creels goes from under it.",
                        ))
        return findings

    @staticmethod
    def _called(node):
        return getattr(node.func, "attr", getattr(node.func, "id", ""))

    @staticmethod
    def _argument(node, name, position):
        for word in node.keywords:
            if word.arg == name:
                return word.value
        return node.args[position] if len(node.args) > position else None

    def _batch_removed(self, node):
        """The batch expression a call takes off the shelf, or None."""
        name = self._called(node)
        if name == "cost_of_removing":
            # item.cost_of_removing(warehouse, quantity, lot) or cost_of_removing(item, warehouse, quantity, lot)
            lot = self._argument(node, "lot", 2 if isinstance(node.func, ast.Attribute) else 3)
        elif name == "create" and "StockMovement" in ast.unparse(node.func):
            lot = self._argument(node, "lot", 99)
            quantity = self._argument(node, "quantity", 99)
            kind = self._argument(node, "movement_type", 99)
            # Going out: the quantity negated, on a movement that is not an arrival (a reversal that
            # negates an outbound row's quantity puts stock back).
            if not (isinstance(quantity, ast.UnaryOp) and isinstance(quantity.op, ast.USub)):
                return None
            if kind is not None and any(word in ast.unparse(kind) for word in ("RECEIPT", "TRANSFER_IN")):
                return None
        else:
            return None
        if lot is None or (isinstance(lot, ast.Constant) and lot.value is None):
            return None
        return lot

    def per_unit_withdrawal_rates(self, labels, sources):
        """
        A withdrawal priced at a rate rather than at the total it takes.

        cost_of_removing() is a total: under FIFO the units span layers,
        under specific identification the batch decides, and a rate
        multiplied back up is not what the shelf gives up. Clearing three
        cases out of inspection at a rate for three eaches turned 960 of
        stock into 840; a write-down at a four-place rate booked 3,333.30
        where the shelf gave up 3,333.33. A move between shelves is
        move_stock(); a posting books the total.

        A function that returns what a rate gives hands the rate on, and a
        call to it asks the rate as surely (O259): one module's helper
        returning average_cost_at() went unseen where another module
        multiplied it up. A call is followed where _call_graph resolves it,
        into any module; unresolved (`obj.m()`), by name inside its own
        module only. An allowed function is followed into all the same: its
        reason says why it may ask, not that each caller books nothing.
        """
        functions, calls = self._call_graph(labels, sources)

        def allowed(label, path, qualified):
            return f"{label}/{path.name}" in self.PER_UNIT_RATE_ALLOWED or \
                f"{label}/{path.name}:{qualified}" in self.PER_UNIT_RATE_ALLOWED

        # Only what a function returns hands a rate on; a rate it asks and books is reported where it asks.
        returned = {}
        for key, (_label, _path, _module, fn, _qualified) in functions.items():
            lines = {node.lineno for statement in ast.walk(fn) if isinstance(statement, ast.Return)
                     and statement.value is not None
                     for node in ast.walk(statement.value) if isinstance(node, ast.Call)}
            returned[key] = [call for call in calls[key] if call[1] in lines]
        handing_on = self._followed(functions, returned, set(self.PER_UNIT_RATES))
        local = {}
        for module, qualified in handing_on:
            local.setdefault(module, set()).add(qualified.rsplit(".", 1)[-1])
        findings = []
        for key, (label, path, _module, fn, qualified) in sorted(functions.items(), key=lambda item: (
                item[1][0], str(item[1][1]), item[1][3].lineno)):
            if allowed(label, path, qualified):
                continue
            for call in calls[key]:
                name, line, target = call
                if name in self.PER_UNIT_RATES:
                    said = f"asks {name}()"
                elif self._means(key, call, (), handing_on, local):
                    said = f"asks {name}(), which hands on a rate per unit"
                else:
                    continue
                # A call inside a nested function is the nested function's to answer.
                inner = max((other for other in ast.walk(fn) if isinstance(other, (ast.FunctionDef, ast.AsyncFunctionDef))
                             and other.lineno <= line <= other.end_lineno), key=lambda other: other.lineno)
                if inner is not fn:
                    continue
                findings.append((
                    "per-unit withdrawal rate",
                    f"{label}/{path.name}:{line} {said}; book what cost_of_removing() "
                    "says leaving takes, the total, or move it with move_stock().",
                ))
        return findings

    def guard_bypasses_by_hand(self, labels, sources):
        """
        A record's own save() guard passed by hand: a flag set, the record saved, the flag cleared. One copy,
        AuditModel.write_past_its_guard, sets it for that one save and clears it however the save ends; twenty
        hand copies in eighteen modules each wrote it (the redundant-code audit of 16 November), and a copy that left the flag set
        would let the object's next save through the guard too.
        """
        findings = []
        shape = re.compile(r"self\.(_\w+) = True\n\s+try:\n\s+(?:super\(\)|self)\.save\(")
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                for match in shape.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    findings.append((
                        "guard passed by hand",
                        f"{label}/{path.name}:{line} sets {match.group(1)} around a save() by hand: call "
                        f"self.write_past_its_guard(fields, flag=\"{match.group(1)}\") instead.",
                    ))
        return findings

    def movements_written_around_save(self, labels, sources):
        """
        Stock movements written or changed without StockMovement.save().

        Its save() is where every movement is restated in the stocking unit
        and refused below zero, out of a batch or a bin that has not got
        it, unless the warehouse allows it; a bulk insert or a queryset
        update goes round all of it, and round the append-only rule.
        """
        findings = []
        shape = re.compile(r"StockMovement\.objects\b[^\n]*\.(bulk_create|bulk_update|update)\(")
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                for match in shape.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    findings.append((
                        "movement written around save",
                        f"{label}/{path.name}:{line} writes stock movements with {match.group(1)}(), "
                        "past the checks StockMovement.save() makes. Create them one by one.",
                    ))
        return findings

    # How an item's stock is counted and valued, fixed once it has moved (Item.COUNTED_AS, its inventory account;
    # ItemTemplate.FROZEN_UNDER_STOCK): save() refuses the change, and a queryset update goes round the refusal.
    COUNTED_AS_FIELDS = {"uom", "uom_id", "track_inventory", "costing_method", "tracking",
                         "inventory_account", "inventory_account_id"}

    def item_counting_changed_around_save(self, labels, sources):
        """
        An item's (or a product's) unit, costing method, tracking or inventory account set by a queryset update.

        Item.save() refuses each once the item's stock has moved (O330, L5), since every movement was counted and
        valued as it stood; an update() of the same field strands the stock as surely and asks nothing. Tracking
        switched on that way over held stock was 35 test fixtures before L5. Set it on the item and save() it.
        """
        import ast

        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or ".update(" not in text:
                    continue
                try:
                    tree = ast.parse(text)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "update"):
                        continue
                    receiver = ast.unparse(node.func.value)
                    if not (re.match(r"(Item|ItemTemplate)\.objects\b", receiver) or receiver.endswith(".variants")):
                        continue
                    fields = sorted({keyword.arg for keyword in node.keywords} & self.COUNTED_AS_FIELDS)
                    if fields:
                        findings.append((
                            "item counting changed around save",
                            f"{label}/{path.name}:{node.lineno} sets {', '.join(fields)} by update(), past the "
                            "refusal Item.save() makes once the stock has moved. Set it on the item and save() it.",
                        ))
        return findings

    def posted_admin_rule_copied(self, labels, sources):
        """
        An admin permission written against `posted` outside core's one rule
        (apps/core/admin_mixins.py, PostedImmutableAdminMixin and its inline).
        Three copies stood (O45), one refusing the delete alone and one
        answering yes without asking the user's permission at all.
        """
        findings = []
        shape = re.compile(r"def has_(add|change|delete)_permission\(self[^)]*\):\n(?:[^\n]*\n){0,3}?[^\n]*(?:\.posted\b|_posted\(|_is_posted\()")
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or path.name == "admin_mixins.py":
                    continue
                for match in shape.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    findings.append((
                        "posted-document admin rule copied",
                        f"{label}/{path.name}:{line} answers has_{match.group(1)}_permission from posted; "
                        "use PostedImmutableAdminMixin (apps/core/admin_mixins.py).",
                    ))
        return findings

    # Arrivals written with no one leg they came from, with the reason.
    ARRIVALS_POOLED = {
        "manufacturing/rebatch.py": "several batches pooled into others on one shelf, followed by its share "
                                    "(rebatch.pooled_into, registered with inventory.costing)",
    }

    def arrivals_without_their_departure(self, labels, sources):
        """
        A transfer-in written without `moved_from`, the leg that took the
        goods off the other shelf.

        What is put on goods after they moved (landed freight, its release)
        is followed along that link to wherever they went. Followed by
        transfer steps alone, goods cleared out of inspection were gone at
        the clearance: a release credited cost of sales 80 and the stock
        room kept it (O210). move_stock() records it; anything else that
        writes an arrival names its departure.
        """
        import ast

        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                key = f"{label}/{path.name}"
                if key in self.ARRIVALS_POOLED or "TRANSFER_IN" not in text:
                    continue
                try:
                    tree = ast.parse(text)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "create"
                            and ast.unparse(node.func.value) == "StockMovement.objects"):
                        continue
                    named = {keyword.arg: ast.unparse(keyword.value) for keyword in node.keywords}
                    if "TRANSFER_IN" in named.get("movement_type", "") and "moved_from" not in named:
                        findings.append((
                            "arrival without its departure",
                            f"{key}:{node.lineno} writes a transfer-in without moved_from, so what is "
                            "put on the goods later is not followed to it. Move them with move_stock().",
                        ))
        return findings

    # Files whose matches are not moments in UTC, with the reason.
    LOCAL_ALREADY = {
        "manufacturing/dispatch.py": "build() turns start_at into naive plant time first",
    }
    # What a .date() may be taken of: a moment already at the plant, or a naive one parsed from text.
    NAIVE_OR_LOCAL = {"localtime", "strptime", "make_naive"}

    # Figures from a request read with Decimal() on purpose, each with its reason; the register takes them off.
    NUMBERS_READ_ON_PURPOSE = {
        "hr/payroll_views.py:calculate": "hours per employee, refused when not finite or negative in place; "
                                         "hr's own code, owned this round by the hr agent: to move onto number()",
    }

    def numbers_read_around_the_reader(self, labels, sources):
        """
        A Decimal made straight from what a request sent (O318).

        Decimal(str(...)) takes "Infinity" and "NaN": proceeds of Infinity on
        an asset's disposal answered 500, and a promise for -5 metres gave a
        date. apps.core.api.number refuses what is not a finite number, a
        sign the field does not take and more places than it holds, beside
        the field. Read off the code: a Decimal() whose argument names the
        request, or a name a function took from the request (`value =
        request.data.get(...)`, a loop over it, `data = request.data`).
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                if f"{label}/{path.name}" == "core/api.py":
                    continue  # the reader itself
                for function, line in self._decimals_from_a_request(ast.parse(text)):
                    key = f"{label}/{path.name}:{function}"
                    if key in self.NUMBERS_READ_ON_PURPOSE:
                        continue
                    findings.append((
                        "number read around the reader",
                        f"{label}/{path.name}:{line} ({function}) makes a Decimal from the request: read it "
                        "with apps.core.api.number, which refuses NaN, Infinity, a wrong sign and extra places "
                        "in words.",
                    ))
        return findings

    @staticmethod
    def _decimals_from_a_request(tree):
        """
        (function name, line) of each Decimal(...) in `tree` whose argument
        is what a request sent: request.data, query_params, POST or GET, a
        .get() or an item of them, or a name a function took from one (an
        assignment, a loop over it), through str(), .strip() and `or`.
        Computed from a request is not read from it: a ledger's opening
        from a date the request gave is not asked.
        """
        reads = {"data", "query_params", "POST", "GET"}
        passes = {"get", "getlist", "strip", "replace", "items", "values", "lower"}

        def is_request(node):
            return (isinstance(node, ast.Name) and node.id == "request") or (
                isinstance(node, ast.Attribute) and node.attr == "request")

        def read(node, taken):
            if isinstance(node, ast.BoolOp):
                return any(read(value, taken) for value in node.values)
            if isinstance(node, ast.IfExp):
                return read(node.body, taken) or read(node.orelse, taken)
            if isinstance(node, ast.Name):
                return node.id in taken
            if isinstance(node, ast.Attribute):
                return (node.attr in reads and is_request(node.value)) or read(node.value, taken)
            if isinstance(node, ast.Subscript):
                return read(node.value, taken)
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id in ("str", "list", "dict"):
                    return any(read(arg, taken) for arg in node.args)
                if isinstance(func, ast.Attribute) and func.attr in passes:
                    return read(func.value, taken)
            return False

        def names(node):
            return {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)}

        def is_decimal(call):
            func = call.func
            return (isinstance(func, ast.Name) and func.id == "Decimal") or (
                isinstance(func, ast.Attribute) and func.attr == "Decimal")

        functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        by_name = {function.name: function for function in functions}

        def parameters(function):
            return [arg.arg for arg in [*function.args.posonlyargs, *function.args.args]]

        def taken_in(function, seeded):
            taken = set(seeded)
            for _ in range(3):  # a name taken from a name taken from the request
                for node in ast.walk(function):
                    if isinstance(node, ast.Assign) and read(node.value, taken):
                        taken |= set().union(*(names(target) for target in node.targets))
                    elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None \
                            and read(node.value, taken):
                        taken |= names(node.target)
                    elif isinstance(node, (ast.For, ast.comprehension)) and read(node.iter, taken):
                        taken |= names(node.target)
            return taken

        # A helper handed what the request sent (review_sechr F2: `_margin(params, ...)` with `params =
        # request.query_params`): its parameter is the request's too. Followed through calls by name in the module.
        seeds = {function.name: set() for function in functions}
        for _ in range(3):
            for function in functions:
                taken = taken_in(function, seeds[function.name])
                for node in ast.walk(function):
                    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                            and node.func.id in by_name):
                        continue
                    callee = by_name[node.func.id]
                    names_of = parameters(callee)
                    for position, arg in enumerate(node.args):
                        if position < len(names_of) and read(arg, taken):
                            seeds[callee.name].add(names_of[position])
                    for keyword in node.keywords:
                        if keyword.arg and read(keyword.value, taken):
                            seeds[callee.name].add(keyword.arg)

        found = set()
        for function in functions:
            taken = taken_in(function, seeds[function.name])
            for node in ast.walk(function):
                if isinstance(node, ast.Call) and is_decimal(node) and any(read(arg, taken) for arg in node.args):
                    found.add((function.name, node.lineno))
        return sorted(found, key=lambda pair: pair[1])

    DJANGO_LOOKUP = re.compile(r"^[ \t]*from django\.shortcuts import [^\n]*\bget_object_or_404\b", re.M)

    def lookups_that_answer_500(self, labels, sources):
        """
        Django's get_object_or_404 in the application (O609). Handed an id a request sent, it raises ValueError on
        "abc", "1.5" or a picker left blank, and that was a 500. Sixteen files called it 79 times, 47 of them on a
        field the request sent (the control chart's item among them) and others on a URL's id an action looked up
        itself rather than through get_object(). DRF's own (rest_framework.generics) answers 404 for those; where
        the id is a field of the body, apps.core.api.record_or_404 says so beside the field, which is better still.
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                for match in self.DJANGO_LOOKUP.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    findings.append((
                        "lookup that answers 500",
                        f"{label}/{path.name}:{line} imports django.shortcuts.get_object_or_404, a 500 on an id that "
                        "is not a number: import it from rest_framework.generics, or read a field of the body with "
                        "apps.core.api.record_or_404.",
                    ))
        return findings

    def greenwich_dates(self, labels, sources):
        """
        A date taken from a moment in UTC rather than at the plant.

        `timezone.now().date()` and `posted_at.date()` read the day in
        Greenwich: in Kolkata everything between midnight and 05:30 lands
        on the day before. A test suite running on UTC cannot see it, so
        it is checked here. The plant's day is `timezone.localdate()`, or
        `to_date()` of the moment.

        Any `.date()` is asked, not only those two spellings (O246): an
        aware moment handed in (a portal's acknowledgement, an API's
        datetime) is the UTC day too, and gst/einvoice.py took one from 28
        September until a Kolkata run met it. Read off the code, not its
        text: a `.date()` of `localtime(...)`, of a naive `strptime(...)`
        or of `make_naive(...)` passes, and so does one in a function that
        asks `is_aware()` itself (to_date(), a shift's day).
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                if f"{label}/{path.name}" in self.LOCAL_ALREADY:
                    continue
                for number in self._utc_days(ast.parse(text)):
                    findings.append((
                        "greenwich date",
                        f"{label}/{path.name}:{number} takes the UTC day of a moment; "
                        "use timezone.localdate() or to_date().",
                    ))
        return findings

    @classmethod
    def _utc_days(cls, tree):
        """The lines of `tree` that take .date() of what may be an aware moment."""
        functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        lines = set()
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "date"
                    and not node.args and not node.keywords):
                continue
            taken_of = node.func.value
            if isinstance(taken_of, ast.Call):
                called = taken_of.func
                name = called.attr if isinstance(called, ast.Attribute) else getattr(called, "id", "")
                if name in cls.NAIVE_OR_LOCAL:
                    continue
            around = [fn for fn in functions if fn.lineno <= node.lineno <= fn.end_lineno]
            inner = max(around, key=lambda fn: fn.lineno, default=None)
            # is_aware(x) excuses only a .date() taken of something that names x: one question about one
            # moment let every .date() of the function through (O246 review F4).
            asked = set()
            for call in ast.walk(inner) if inner is not None else ():
                called = getattr(call, "func", None)
                if isinstance(call, ast.Call) and call.args and getattr(
                        called, "attr", getattr(called, "id", "")) == "is_aware":
                    asked.add(ast.unparse(call.args[0]))
            named = {ast.unparse(part) for part in ast.walk(taken_of) if isinstance(part, (ast.Name, ast.Attribute))}
            if asked & named:
                continue
            lines.add(node.lineno)
        return sorted(lines)

    def dead_class_attributes(self, labels, sources):
        """
        A class body that says one name twice keeps only the second, and
        whatever the first said is not so. The journal entry serializer
        assigned its read-only fields twice, the second without the ones
        the first protected, so an entry made by hand could claim to
        reverse a payment's and block its void; a viewset lost an action's
        permission the same way. A test class that names two tests alike
        runs one of them.
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "migrations" in path.parts:
                    continue
                for node in ast.walk(ast.parse(text)):
                    if not isinstance(node, ast.ClassDef):
                        continue
                    said = {}
                    for statement in node.body:
                        for name in self._names_bound(statement):
                            if name in said:
                                findings.append((
                                    "dead class attribute",
                                    f"{label}/{path.name}:{said[name]} {node.name}.{name} is said again at line "
                                    f"{statement.lineno}, and only the second counts.",
                                ))
                            said[name] = statement.lineno
        return findings

    @staticmethod
    def _names_bound(statement):
        if isinstance(statement, ast.Assign):
            return [target.id for target in statement.targets if isinstance(target, ast.Name)]
        if isinstance(statement, ast.AnnAssign) and statement.value is not None and isinstance(statement.target, ast.Name):
            return [statement.target.id]
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # A property's setter, and an overload, name the function again on purpose.
            for decorator in statement.decorator_list:
                if isinstance(decorator, ast.Attribute) and decorator.attr in ("setter", "deleter", "getter"):
                    return []
                if (decorator.id if isinstance(decorator, ast.Name) else getattr(decorator, "attr", "")) == "overload":
                    return []
            return [statement.name]
        return []

    def unread_settings(self, code):
        """
        A settings field nothing reads is a feature that looks handled.

        Four of twenty-six findings were exactly this, including the same
        settlement discount twice.
        """
        company = django_apps.get_model("core", "Company")
        findings = []
        for field in company._meta.get_fields():
            if not isinstance(field, models.Field) or field.auto_created:
                continue
            if field.name in ("id", "name", "created_at", "updated_at"):
                continue
            # A read looks like company.field, .field_id, or "field" in a
            # values()/update_fields list.
            # The declaration reads "name = models.X(", which does not
            # match ".name", so any hit at all is a genuine read.
            pattern = rf"\.{re.escape(field.name)}(_id)?\b"
            hits = len(re.findall(pattern, code))
            if hits == 0:
                findings.append((
                    "inert setting",
                    f"Company.{field.name} is declared but never read — "
                    "configurable and doing nothing.",
                ))
        findings += self.unread_figures(code)
        return findings

    def unread_figures(self, code, checks_only=None):
        """
        A statutory figure no engine reads (hr.statutory.FigureKind): loaded,
        confirmed by the Controller, and changing nothing. ESI's rates and
        the bonus percentages were exactly this (g24). A mention in the
        go-live check (hr/statutory_check.py) asks whether one is confirmed;
        it is not a read, nor is the list of each engine's figures
        (statutory.ENGINE_FIGURES) that go-live asks.
        """
        from apps.hr.statutory import FigureKind

        if checks_only is None:
            from pathlib import Path

            hr = Path(django_apps.get_app_config("hr").path)
            checks_only = (hr / "statutory_check.py").read_text()
            # The list of each engine's figures names them all; it is what go-live asks, not a read.
            declared = (hr / "statutory.py").read_text()
            checks_only += declared[declared.index("PF_FIGURES ="):declared.index("def read_figure")]
        findings = []
        for kind in FigureKind:
            pattern = rf"FigureKind\.{kind.name}\b"
            if len(re.findall(pattern, code)) - len(re.findall(pattern, checks_only)) <= 0:
                findings.append((
                    "inert setting",
                    f"The statutory figure {kind.label!r} is loaded and confirmed but no engine reads it.",
                ))
        return findings

    # -- shape 1: mirror gap ---------------------------------------------
    def untested_corrections(self, code, tests):
        """Every correction path needs a test, or it was built forwards only."""
        findings = []
        for method in CORRECTION_METHODS:
            if not re.search(rf"def {method}\b", code):
                continue
            if re.search(rf"\b{method}\b", tests):
                continue
            if False:
                pass
            findings.append((
                "untested correction",
                f"{method}() exists but no test mentions it — a reverse path "
                "nobody has exercised.",
            ))
        return findings

    # -- shape 4/5: posted documents ------------------------------------
    # -- shape 1, mirror gap between the admin and everywhere else ----------
    # Rules clean() asks that save() leaves alone on purpose, with why.
    ADMIN_ONLY_ON_PURPOSE = {
        "accounting.JournalLine": "a manual line is refused by its serializer, both sides at once by the "
                                  "database; posting a zero-value document writes a zero line on purpose",
    }

    def admin_only_rules(self, labels):
        """
        A model whose clean() states a rule its save() never runs.

        Django's admin calls full_clean(); DRF's serializers and the code
        that builds documents never do. A probe found 33 rules held only
        in the admin: an order to a party that is no customer, a delivery
        line off another order, an account under itself. clean() may call
        checks of its own; each must be one save() calls too, or save()
        must call clean() itself.
        """
        findings = []
        for label in labels:
            for model in django_apps.get_app_config(label).get_models():
                clean = model.__dict__.get("clean")
                if clean is None or f"{label}.{model.__name__}" in self.ADMIN_ONLY_ON_PURPOSE:
                    continue
                saved = set()
                for cls in model.__mro__:
                    if cls is models.Model:
                        break
                    if "save" in cls.__dict__:
                        saved = self._self_calls(cls.__dict__["save"])
                        break
                if saved & {"clean", "full_clean"}:
                    continue
                body = ast.parse(textwrap.dedent(inspect.getsource(clean))).body[0].body
                body = [node for node in body
                        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
                if body and all(self._is_self_call(node, saved) for node in body):
                    continue
                findings.append((
                    "rule only the admin runs",
                    f"{label}.{model.__name__}.clean() asks something its save() does not: "
                    "move it into a check both call.",
                ))
        return findings

    @staticmethod
    def _self_calls(function):
        tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
        return {node.func.attr for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "self"}

    @staticmethod
    def _is_self_call(node, saved):
        return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and isinstance(node.value.func.value, ast.Name) and node.value.func.value.id == "self"
                and node.value.func.attr in saved)

    # Posted documents still deletable, found when the check was written
    # and reported to the module that owns each rather than fixed from
    # outside it. Each comes off when its guard lands: an entry the check
    # no longer needs is reported as stale.
    # O205 took the last two off: a posted adjustment and a posted count refuse it.
    DELETABLE_REPORTED = {}

    def mutable_posted_documents(self, labels, sources):
        """
        A posted document that can still be edited is not posted, and nor
        is one that can still be deleted: its stock movements and its
        entry stay, with nothing left to say why. Its lines refusing their
        own delete does not cover it, because they go with it by cascade,
        which never asks them. A supervisor deleted a posted issue, entry
        and booking over the API, and only save() was being asked here.
        """
        findings, reported = [], set()
        for label in labels:
            code = non_test_text(sources[label])
            for model in django_apps.get_app_config(label).get_models():
                # Posted is a flag on some documents and a status on others
                # (a pay run, a remittance). Either can be deleted; the
                # edit guard is asked of the flag, which is all it reads.
                names = {f.name for f in model._meta.get_fields()}
                # Published is posted by another name (O277): a cost version's revaluation.
                word = "published" if "published_at" in names else "posted"
                flagged = "posted" in names or "published_at" in names
                status = next((f for f in model._meta.fields if f.name == "status"), None)
                if not flagged and not (status is not None and "posted" in dict(status.choices or ())):
                    continue
                body = self._class_body(code, model.__name__)
                if body is None:
                    continue
                key = f"{label}.{model.__name__}"
                for method, shape, refusing in (
                    ("save", "mutable posted document", "edits"),
                    ("delete", "deletable posted document", "deletion"),
                ):
                    if method == "save" and not flagged:
                        continue
                    if self._guards_posted(model, code, method, word):
                        continue
                    if method == "delete" and key in self.DELETABLE_REPORTED:
                        reported.add(key)
                        continue
                    findings.append((
                        shape,
                        f"{key} can be posted but has no {method}() guard refusing "
                        f"{refusing} once posted.",
                    ))
        findings += [("stale exemption", f"{key} refuses deletion now; take it off DELETABLE_REPORTED.")
                     for key in sorted(set(self.DELETABLE_REPORTED) - reported)
                     if key.split(".")[0] in labels]
        return findings

    def weighed_records_written_over_the_api(self, labels, sources, written=None):
        """
        A record of something weighed is a measurement, posted in all but
        name: piece pay, the trace and the variance stand on it (O272). A
        supervisor edited a weighed roll's metres and deleted the roll over
        the API, its kilogrammes left on the shelf. Any model with a
        weighed_at that a route of its own writes refuses both, saying
        weighed, in save() and delete().
        """
        written = self._written_by_own_route() if written is None else written
        findings = []
        for label in labels:
            code = non_test_text(sources[label])
            for model in django_apps.get_app_config(label).get_models():
                if model not in written or "weighed_at" not in {f.name for f in model._meta.fields}:
                    continue
                body = self._class_body(code, model.__name__)
                if body is None:
                    continue
                for method in ("save", "delete"):
                    if not self._raises_when(body, method, "weighed"):
                        findings.append((
                            "weighed record written over the api",
                            f"{label}.{model.__name__} is written by a route of its own and its {method}() "
                            "does not refuse once weighed.",
                        ))
        return findings

    @staticmethod
    def _closed_states(model):
        """
        The states in which a document's lines take no change, as the document says (O442): its
        CLOSED_STATES, else posted, a flag on some documents and a status on others (a pay run, a
        remittance). None when it says nothing: a document known by status alone (a transfer in
        transit) was invisible to every check asking "posted", which is how O435 was found by hand.
        """
        declared = getattr(model, "CLOSED_STATES", None)
        if declared is not None:
            return tuple(declared)
        if "posted" in {f.name for f in model._meta.get_fields()}:
            return ("posted",)
        status = next((f for f in model._meta.fields if f.name == "status"), None)
        if status is not None and "posted" in dict(status.choices or ()):
            return ("posted",)
        return None

    @classmethod
    def _is_posted_document(cls, model):
        """A document with states its lines take no change in: posted, or what it declares (O442)."""
        return bool(cls._closed_states(model))

    @staticmethod
    def _status_choices(model):
        status = next((f for f in model._meta.fields if f.name == "status"), None)
        return [value for value, _ in (status.choices or ())] if status is not None else []

    @staticmethod
    def _written_by_own_route():
        """Every model an API route of its own creates, edits or deletes."""
        from django.urls import get_resolver
        from rest_framework import mixins

        writers = (mixins.CreateModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin)
        written = set()

        def walk(patterns):
            for pattern in patterns:
                if hasattr(pattern, "url_patterns"):
                    walk(pattern.url_patterns)
                    continue
                view = getattr(pattern.callback, "cls", None)
                if view is None or not issubclass(view, writers):
                    continue
                queryset = getattr(view, "queryset", None)
                serializer = getattr(view, "serializer_class", None)
                model = (queryset.model if queryset is not None
                         else getattr(getattr(serializer, "Meta", None), "model", None))
                if model is not None:
                    written.add(model)

        walk(get_resolver().url_patterns)
        return written

    # Lines of posted documents, reachable by their own route, that ask only
    # the document they join, unlocked: found when the check was widened to
    # lines (O82) and reported to the module that owns each rather than fixed
    # from outside it. Each comes off when it calls answer_to_its_document.
    LINES_REPORTED = {}
    # Rows hanging off a posted document that are not its lines, with the reason.
    NOT_LINES = {
        "sales.InvoicePayment": "an allocation: deleting it is how it is undone, posted invoice or not",
        "purchasing.BillPayment": "an allocation: deleting it is how it is undone, posted bill or not",
        "sales.DunningNotice": "a notice sent about an invoice, which is always posted",
        "sales.Activity": "a call or a visit logged against a lead in any state; not a line of it",
    }

    def lines_not_answering_to_their_document(self, labels, sources):
        """
        Shared rule B, as far as a machine can see it: a line of a posted
        document that its own API route writes calls answer_to_its_document()
        in save() and in delete(), which holds both the document it leaves
        and the one it joins and asks both.

        The deletable-posted check asked documents only. A posted delivery's
        line was deleted over the API (O66), with the order line reading
        nothing shipped while cost of sales stayed; a line's save() asked
        only the document it moved to, so a Sales Rep moved the only line
        off a posted invoice (O82); and a line added while its bill posted
        read "posted" without the lock (O106).
        """
        from django.db import models as dj

        findings, reported, silent = [], set(), set()
        for model in sorted(self._written_by_own_route(), key=lambda m: m._meta.label):
            label = model._meta.app_label
            if label not in labels:
                continue
            parents = [field.related_model for field in model._meta.fields
                       if isinstance(field, dj.ForeignKey) and field.remote_field.on_delete is dj.CASCADE]
            key = model._meta.label
            for parent in parents:
                # Known by its status alone and silent on which states close it: say so, or no line of it
                # is ever asked about (O442).
                if self._closed_states(parent) is None and self._status_choices(parent) and \
                        parent._meta.label not in silent and key not in self.NOT_LINES:
                    silent.add(parent._meta.label)
                    findings.append((
                        "document silent on its closed states",
                        f"{parent._meta.label} has a status and lines written by their own route ({key}), "
                        "and declares no CLOSED_STATES: say the states its lines take no change in.",
                    ))
                undeclared = set(getattr(parent, "CLOSED_STATES", None) or ()) - set(self._status_choices(parent))
                if undeclared:
                    findings.append(("closed state not a status", f"{parent._meta.label}.CLOSED_STATES names "
                                     f"{', '.join(sorted(undeclared))}, which its status never is."))
            documents = [field for field in model._meta.fields
                         if isinstance(field, dj.ForeignKey) and field.remote_field.on_delete is dj.CASCADE
                         and self._is_posted_document(field.related_model)]
            if not documents or key in self.NOT_LINES:
                continue
            code = non_test_text(sources[label])
            missing = [method for method in ("save", "delete")
                       if not self._calls(model, code, method, "answer_to_its_document(")]
            if not missing:
                continue
            if key in self.LINES_REPORTED:
                reported.add(key)
                continue
            findings.append((
                "line not answering to its document",
                f"{key} is a line of {documents[0].related_model._meta.label}, written by its own route, "
                f"and its {' and '.join(f'{m}()' for m in missing)} do not call answer_to_its_document(): "
                "the document it leaves goes unasked, or unheld.",
            ))
        findings += [("stale exemption", f"{key} answers to its document now; take it off LINES_REPORTED.")
                     for key in sorted(set(self.LINES_REPORTED) - reported) if key.split(".")[0] in labels]
        return findings

    def pay_inputs_not_holding_their_employee(self, labels, sources):
        """
        Shared rule (O20): what a pay run reads holds the person before it
        changes (apps.hr.models.hold_the_employee), as PayRun.post holds
        everyone it pays. Leave cancelled, a rate edited and a timesheet
        approved as the run posted each asked "has a posted run paid on
        this?" without the person's lock, and the run posted at a figure
        that no longer stood. Every hr model naming an employee is a pay
        input (PAY_INPUTS) or says why not (NOT_PAY_INPUTS); a pay input's
        save() and delete() call hold_the_employee(), it names the person in
        locked_before_it(), and its @serialised methods hold that first.
        """
        if "hr" not in labels:
            return []
        from django.apps import apps as registry
        from django.db import models as dj

        from apps.hr.models import NOT_PAY_INPUTS, PAY_INPUTS, Employee

        findings = []
        code = non_test_text(sources["hr"])
        for model in registry.get_app_config("hr").get_models():
            key = model._meta.label
            names = any(isinstance(field, dj.ForeignKey) and field.related_model is Employee
                        for field in model._meta.fields)
            if names and key not in PAY_INPUTS and key not in NOT_PAY_INPUTS:
                findings.append(("pay input unclassified",
                                 f"{key} names an employee: add it to apps.hr.models.PAY_INPUTS, or to "
                                 "NOT_PAY_INPUTS with the reason no pay run reads it."))
        for key in sorted(PAY_INPUTS):
            model = registry.get_model(key)
            missing = [m for m in ("save", "delete") if not self._calls(model, code, m, "hold_the_employee(")]
            if missing or not hasattr(model, "locked_before_it"):
                findings.append(("pay input not holding its employee",
                                 f"{key}: {' and '.join(f'{m}()' for m in missing) or 'locked_before_it()'} "
                                 "does not hold the person first (hold_the_employee)."))
            body = self._class_body(code, model.__name__) or ""
            for match in re.finditer(r"@serialised\(([^)]*)\)\s*\n\s*def (\w+)", body):
                if "held_first" not in match.group(1):
                    findings.append(("pay input not holding its employee",
                                     f"{key}.{match.group(2)}() is @serialised without held_first: it holds the "
                                     "record before the person, the other way round from save()."))
        return findings

    def _calls(self, model, code, method, call):
        """Whether `method` of `model`, or of a class it is built from in the same app, calls `call`."""
        for cls in model.__mro__:
            if cls is models.Model:
                break
            found = self._class_body(code, cls.__name__)
            body = found and self._method_body(found, method)
            if body and call in body:
                return True
        return False

    # Frozen once it moved (shared rule A): the fields a declaration must
    # cover, by what they point at, and by name.
    FROZEN_KINDS = {"inventory.item", "core.unitofmeasure", "core.currency", "accounting.chargetype"}
    FROZEN_NAMES = {"customer", "vendor", "unit_price", "discount_percent"}

    def frozen_fields_uncovered(self, labels, sources):
        """
        Shared rule A: a model that declares FROZEN_ONCE_MOVED covers what an
        edit after shipping, receiving or billing would rewrite (its item,
        unit, charge and currency, its customer or vendor, its price and
        discount, and the document it is a line of), asks
        refuse_changing_what_moved() in save(), and says what moved. And a
        line that a posted document's line names as its `order_line` declares
        it: the delivery line reads its item from there.

        A shipped line's item changed to a gadget had the return put five
        gadgets on the shelf; a received order moved to another vendor was
        billed to them. Each was guarded by nothing but its draft-time
        checks (O65, O68, O96).
        """
        from django.db import models as dj

        findings = []
        named = {field.related_model for model in django_apps.get_models() for field in model._meta.fields
                 if field.name == "order_line" and isinstance(field, dj.ForeignKey)
                 and any(self._is_posted_document(f.related_model) for f in model._meta.fields
                         if isinstance(f, dj.ForeignKey) and f.remote_field.on_delete is dj.CASCADE)}
        for label in labels:
            code = non_test_text(sources[label])
            for model in django_apps.get_app_config(label).get_models():
                key = model._meta.label
                frozen = getattr(model, "FROZEN_ONCE_MOVED", None)
                if frozen is None:
                    if model in named:
                        findings.append(("frozen fields uncovered", f"{key} is named as the order line of a posted "
                                         "document's line and declares no FROZEN_ONCE_MOVED."))
                    continue
                fields = {field.name: field for field in model._meta.fields}
                owed = {name for name, field in fields.items()
                        if name in self.FROZEN_NAMES
                        or (isinstance(field, dj.ForeignKey) and (
                            field.related_model._meta.label_lower in self.FROZEN_KINDS
                            or field.remote_field.related_name == "lines"))}
                for name in sorted(owed - set(frozen)):
                    findings.append(("frozen fields uncovered", f"{key}.{name} can still change once things "
                                     "have moved against it: FROZEN_ONCE_MOVED leaves it out."))
                for name in sorted(set(frozen) - set(fields)):
                    findings.append(("frozen fields uncovered", f"{key}.FROZEN_ONCE_MOVED names {name}, "
                                     "which it does not have."))
                if not self._calls(model, code, "save", "refuse_changing_what_moved("):
                    findings.append(("frozen fields uncovered", f"{key} declares FROZEN_ONCE_MOVED and its save() "
                                     "never asks refuse_changing_what_moved()."))
                if not callable(getattr(model, "what_moved_against_it", None)):
                    findings.append(("frozen fields uncovered", f"{key} declares FROZEN_ONCE_MOVED and cannot say "
                                     "what moved against it (what_moved_against_it)."))
        return findings

    def posted_as_calculated(self, labels, sources):
        """
        A document calculated and then posted, whose post() does not work it
        out again. Everything a calculation read can move before it posts:
        June's run was posted at 4,400.00 after unpaid leave made it
        3,400.00, and two fortnights calculated before either posted both
        paid September's piece work. post() asks again by calling
        check_current(), work_out() or calculate().
        """
        findings = []
        for label in labels:
            documents = {model.__name__ for model in django_apps.get_app_config(label).get_models()}
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                for owner in ast.walk(ast.parse(text)):
                    if not isinstance(owner, ast.ClassDef) or owner.name not in documents:
                        continue
                    methods = {node.name: node for node in owner.body if isinstance(node, ast.FunctionDef)}
                    if "calculate" not in methods or "post" not in methods:
                        continue
                    body = ast.get_source_segment(text, methods["post"]) or ""
                    if not any(call in body for call in ("check_current(", "work_out(", "calculate(")):
                        findings.append((
                            "posted as calculated",
                            f"{label}.{owner.name}.post ({path.name}:{methods['post'].lineno}) posts what "
                            "calculate() worked out without working it out again.",
                        ))
        return findings

    def _guards_posted(self, model, code, method, word="posted"):
        # The guard may be inherited from an abstract base in the same
        # app; a document is guarded if any class it is built from
        # carries one. Each still has to say posted and raise.
        for cls in model.__mro__:
            if cls is models.Model:
                break
            found = self._class_body(code, cls.__name__)
            if word != "posted":
                # Read from the code's structure (review item 5): the word in a
                # comment and any raise beside it passed.
                if found and self._raises_when(found, method, word):
                    return True
                continue
            guard = found and self._method_body(found, method)
            if guard and word in guard and "raise" in guard:
                return True
        return False

    @staticmethod
    def _raises_when(class_text, method, word):
        """
        Whether `method` of the class holds an `if` whose condition names
        `word` (self.is_weighed(), self.posted, before.is_published()) and
        whose body raises. Comments, strings and an unconditioned raise do
        not count: the question is the code's shape, not its words.
        """
        try:
            tree = ast.parse(class_text)
        except SyntaxError:
            return False
        named = lambda node: (isinstance(node, ast.Name) and word in node.id) or (  # noqa: E731
            isinstance(node, ast.Attribute) and word in node.attr)
        for fn in ast.walk(tree):
            if not (isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name == method):
                continue
            for node in ast.walk(fn):
                if (isinstance(node, ast.If) and any(named(part) for part in ast.walk(node.test))
                        and any(isinstance(inner, ast.Raise) for stmt in node.body for inner in ast.walk(stmt))):
                    return True
        return False

    def unconstrained_numbers(self, labels):
        """
        Drafts all carry an empty number, so a plain unique index collides.
        A numbered document needs the partial constraint or it needs none.
        """
        findings = []
        for label in labels:
            for model in django_apps.get_app_config(label).get_models():
                try:
                    field = model._meta.get_field("number")
                except Exception:
                    continue
                if not isinstance(field, models.CharField) or field.unique:
                    continue
                has_partial = any(
                    isinstance(c, models.UniqueConstraint)
                    and "number" in (c.fields or ())
                    and c.condition is not None
                    for c in model._meta.constraints
                )
                if not has_partial:
                    findings.append((
                        "unconstrained number",
                        f"{label}.{model.__name__}.number has no partial unique "
                        "constraint — two documents can share a number.",
                    ))
        return findings

    # Named like a correction and not one, with the reason (corrections_outside_the_rule).
    NOT_A_CORRECTION = {
        "cancel_requested_at": "the request built for the portal; its answer is cancelled_at, which the rule keeps",
        "released_at": "a work order released to the floor, a reservation let go: neither corrects anything",
        "released_by": "a truck let out of the gate without its papers: written in its out-entry, which a save never "
                       "changes (GateVisit refuses any change once it has left), and corrects nothing",
        "credit_released_by": "a load let past the customer's credit by accounts before it ships: written by "
                              "release_credit on a draft, which posting freezes, and corrects nothing",
        "credit_released_at": "when accounts let a load past the customer's credit, beside credit_released_by",
        "credit_released_for": "what the customer would owe with the load as accounts let it go, which the release "
                               "covers and no more, beside credit_released_by",
    }
    CORRECTION_NAMED = re.compile(r"void|cancel|reversed|reversal|taken_back|withdrawn|released")

    def corrections_outside_the_rule(self, labels):
        """
        Shared rule C (core.models.correction_stands) keeps each field CORRECTIONS
        names from being cleared or moved by a save, on every model. A day, a
        moment or a pointer named as a correction and not in that list is
        outside the rule, and a save could undo it: a cancelled self-invoice
        stood again, a voided restatement (O637). Named in CORRECTIONS, or here
        with why it corrects nothing. A model's CORRECTIONS_TAKEN_BACK names
        what it takes back on purpose; an entry that names no field the rule
        keeps on it exempts nothing, and is reported too.
        """
        from apps.core.models import CORRECTIONS

        findings = []
        for label in labels:
            for model in django_apps.get_app_config(label).get_models():
                names = {field.name for field in model._meta.concrete_fields}
                for field in model._meta.concrete_fields:
                    # DateTimeField is a DateField, and a OneToOneField a ForeignKey.
                    if (not isinstance(field, (models.DateField, models.ForeignKey))
                            or not self.CORRECTION_NAMED.search(field.name)
                            or field.name in CORRECTIONS or field.name in self.NOT_A_CORRECTION):
                        continue
                    findings.append((
                        "correction outside the rule",
                        f"{label}.{model.__name__}.{field.name} is named as a correction and correction_stands does "
                        "not keep it: a save could clear or move it. Name it in core.models.CORRECTIONS, or in "
                        "NOT_A_CORRECTION with why it corrects nothing.",
                    ))
                for name in getattr(model, "CORRECTIONS_TAKEN_BACK", {}):
                    if name not in names or name not in CORRECTIONS:
                        findings.append((
                            "correction outside the rule",
                            f"{label}.{model.__name__}.CORRECTIONS_TAKEN_BACK names {name}, which is not a "
                            "correction field of it the rule keeps: the exemption exempts nothing.",
                        ))
        return findings

    def corrections_kept_by_nothing(self, labels):
        """
        Shared rule D (core.models.kept_as_made) keeps what a record recorded
        where its model names what is written after it is made (WRITTEN_AFTER).
        A model with a correction rule C keeps, no WRITTEN_AFTER and no
        save() of its own takes any save after the fact: a doff's net weight
        changed beside the lot it put on the shelf, a variation bill's window
        beside the deliveries it billed (O639). A save() of its own is taken as
        its answer here (the core's abstract bases' are not); whether it keeps
        what it should, a probe asks: a restatement's guarded only how it was
        made. Reported too: a WRITTEN_AFTER or WRITTEN_AGAIN naming no field of
        the model, and a WRITTEN_AGAIN entry WRITTEN_AFTER does not name.
        """
        from apps.core.models import AuditModel, Extensible, TimeStampedModel, corrections_kept

        bases = (AuditModel, Extensible, TimeStampedModel)
        findings = []
        for label in labels:
            for model in django_apps.get_app_config(label).get_models():
                key = f"{label}.{model.__name__}"
                written_after = getattr(model, "WRITTEN_AFTER", None)
                if written_after is None:
                    if corrections_kept(model) and not any(
                            "save" in cls.__dict__ for cls in model.__mro__
                            if cls.__module__.startswith("apps.") and cls not in bases):
                        findings.append((
                            "kept by nothing",
                            f"{key} records a correction and keeps nothing it recorded: no save() of its own, and "
                            "no WRITTEN_AFTER naming what its methods write after it is made, so any save changes "
                            "any field after the fact. Name them (core.models.kept_as_made).",
                        ))
                    continue
                names = {field.name for field in model._meta.concrete_fields}
                again = getattr(model, "WRITTEN_AGAIN", {})
                for name in sorted(set(written_after) - names):
                    findings.append(("kept by nothing", f"{key}.WRITTEN_AFTER names {name}, which is not a field "
                                                        "of it: a misspelt name frees nothing."))
                for name in sorted(set(again) - set(written_after)):
                    findings.append(("kept by nothing", f"{key}.WRITTEN_AGAIN names {name}, which WRITTEN_AFTER "
                                                        "does not: name it there, or take it off."))
        return findings

    # Signed by design, with the reason. Listing them here rather than
    # dropping the check keeps the decision visible.
    SIGNED_BY_DESIGN = {
        "inventory.StockMovement.quantity": "negative is an outbound movement",
        "accounting.BankStatementLine.amount": "negative is money leaving",
        "inventory.StockAdjustmentLine.quantity": "negative writes stock down",
        "inventory.StockTransferStep.quantity": "negative is a hop sent back",
        "inventory.StockValuationSnapshot.quantity": (
            "a fold of movements that may have gone below zero"
        ),
        "gst.GstCashPaymentRow.amount": "negative is a debit note's reverse charge set against its month's",
        "gst.ReverseChargeCredit.amount": "negative is a debit note's credit given back with its paid tax",
    }

    def unsigned_money(self, labels):
        """An amount that may be negative where nothing expects one."""
        watched = ("amount", "quantity", "unit_price", "quantity_received",
                   "quantity_shipped")
        findings = []
        for label in labels:
            for model in django_apps.get_app_config(label).get_models():
                constrained = " ".join(
                    str(getattr(c, "check", "")) for c in model._meta.constraints
                )
                for field in model._meta.get_fields():
                    if not isinstance(field, models.DecimalField):
                        continue
                    if field.name not in watched or field.null:
                        continue
                    key = f"{label}.{model.__name__}.{field.name}"
                    if key in self.SIGNED_BY_DESIGN:
                        continue
                    if field.name not in constrained:
                        findings.append((
                            "unsigned money",
                            f"{label}.{model.__name__}.{field.name} has no check "
                            "constraint on its sign.",
                        ))
        return findings

    # -- shape 1: a draft still editable after it posted something -------
    def entries_kept_past_the_edit_guard(self, labels, sources):
        """
        An entry a record keeps, set by a step that leaves its status alone.

        A record's save() guard is usually keyed to its status: a draft may
        change, an issued one may not. A fixed asset capitalised from a bill
        keeps the entry that put its cost on the asset account and stays a
        draft, so the guard let a capitalised draft be repriced to 15,000
        against 12,000 posted, or moved off the account it was posted to.
        Asked of the code: wherever an entry such a record keeps is set
        without its status changing in the same step, its save() must name
        that entry, or what the entry posted can be edited away.
        """
        from apps.accounting.models import JournalEntry

        steps = []
        for label in OUR_APPS:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                for node in ast.parse(text).body:
                    owner = node.name if isinstance(node, ast.ClassDef) else ""
                    functions = node.body if isinstance(node, ast.ClassDef) else [node]
                    for fn in functions:
                        if not isinstance(fn, ast.FunctionDef):
                            continue
                        assigned = {target.attr for statement in ast.walk(fn) if isinstance(statement, ast.Assign)
                                    for each in statement.targets
                                    for target in (each.elts if isinstance(each, ast.Tuple) else [each])
                                    if isinstance(target, ast.Attribute)}
                        steps.append((path, owner, fn.name, ast.unparse(fn), assigned))
        findings = []
        for label in labels:
            code = non_test_text(sources[label])
            for model in django_apps.get_app_config(label).get_models():
                if "status" not in {field.name for field in model._meta.fields}:
                    continue
                kept = [field.name for field in model._meta.fields
                        if field.is_relation and field.related_model is JournalEntry]
                body = self._class_body(code, model.__name__) or ""
                guard = self._method_body(body, "save") or ""
                for name in kept:
                    if re.search(rf"\b{name}(_id)?\b", guard):
                        continue
                    for path, owner, function, text, assigned in steps:
                        if owner != model.__name__ and not re.search(rf"\b{model.__name__}\b", text):
                            continue
                        if name in assigned and "status" not in assigned:
                            findings.append((
                                "draft that posted",
                                f"{label}.{model.__name__}.{name} is set by {owner + '.' if owner else ''}"
                                f"{function} ({path.name}) with the status left as it was, and save() "
                                "never names it: what that entry posted can still be edited.",
                            ))
                            break
        return findings

    # -- shape 4: a setting read live by a later posting ------------------
    # Functions that walk a document's payment allocations whole, with why: each
    # shows a voided payment as well as the money, so it reads every row.
    READS_EVERY_ALLOCATION = {
        "sales.customer_statement": "a statement shows the money in and, on its own day, the bounce back out "
                                    "(_payment_entries)",
        "accounting.standing_allocations": "the rule itself",
    }

    @staticmethod
    def _functions(sources, label):
        """
        (key, name, source text) of every function and method in a module's code, tests and
        migrations left out. The key names a method by its class (label.Class.method), so two of
        one name in a module are two; the name is how a finding shows it (label.method (Class)).
        """
        for path, text in sources[label].items():
            if "test" in path.name or "migrations" in path.parts:
                continue
            for node in ast.parse(text).body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{label}.{node.name}", f"{label}.{node.name}", ast.get_source_segment(text, node) or ""
                elif isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            yield (f"{label}.{node.name}.{item.name}", f"{label}.{item.name} ({node.name})",
                                   ast.get_source_segment(text, item) or "")

    # Any use of a document's allocations as rows: walked, filtered, summed in the database.
    ALLOCATIONS_READ = re.compile(
        r"\bpayment_allocations\.(all|filter|exclude|aggregate|annotate|values|values_list|iterator|order_by)\(")

    def allocations_counted_past_a_void(self, labels, sources):
        """
        A document's payment allocations read as rows, a voided payment counted with the rest.

        A debit note's refund counted every allocation: the vendor's 300 refund bounced and
        the note still read settled while the payable held 300 (O53). Commission on
        collection paid on a bounced cheque (O74). What stands is
        accounting.settlement.standing_allocations(); a function that must see every row
        says why in READS_EVERY_ALLOCATION. Any reading counts, not only .all(): a filter or
        an aggregate over them counts the bounce the same (review F11).
        """
        findings = []
        for label in labels:
            for key, name, text in self._functions(sources, label):
                if key in self.READS_EVERY_ALLOCATION:
                    continue
                if self.ALLOCATIONS_READ.search(text):
                    findings.append((
                        "allocations counted past a void",
                        f"{name} reads payment_allocations as rows; a bounced payment counts with the "
                        "rest. Ask settlement.standing_allocations(), or say why in "
                        "READS_EVERY_ALLOCATION.",
                    ))
        return findings

    # The company's account settings money held is taken from, read however.
    HELD_SETTING = re.compile(r"\b(customer_deposit_account|vendor_prepayment_account)\b|Company\.get\(\)")
    HELD_SETTING_NAMED = re.compile(r"\b(customer_deposit_account|vendor_prepayment_account)\b")

    def drawdowns_from_todays_setting(self, labels, sources):
        """
        Money held drawn down off the account the company names today.

        A prepayment paid into 1400 was drawn off 1401 once the setting moved: 1400 kept
        +15 and 1401 went to -15 (O105). The held account is the one the money went to,
        as its document's line booked it; a function that calls post_drawdown() reads no
        Company setting, held in a variable or not, and calls no function of its module
        that does (review F11).
        """
        findings = []
        for label in labels:
            functions = list(self._functions(sources, label))
            reading = {key.rsplit(".", 1)[-1] for key, _, text in functions
                       if self.HELD_SETTING_NAMED.search(text) and "post_drawdown(" not in text}
            for key, name, text in functions:
                if "post_drawdown(" not in text:
                    continue
                called = set(re.findall(r"\b(\w+)\(", text))
                if self.HELD_SETTING.search(text) or called & reading:
                    findings.append((
                        "drawdown from today's setting",
                        f"{name} draws money held down off a Company setting read now"
                        + (f" (through {', '.join(sorted(called & reading))})" if called & reading else "")
                        + "; take the account the deposit or prepayment was booked to.",
                    ))
        return findings

    def opening_kinds_brought_in_twice(self, handlers=None):
        """
        An opening import kind that does not ask whether its position is already in.

        The opening-balances file run twice posted the bank's 2,50,000 twice (O280); the
        opening-stock file run twice doubled the shelf and credited the opening-balance
        account twice (O313), while the open invoices and bills refused a repeat. Every kind
        that brings the opening position in names its handler in `importer.OPENING`, and
        each handler asks `once_only()` before it writes; a kind named open... that is not
        in the map is reported as well.
        """
        from apps.imports import importer

        findings = []
        if handlers is None:
            handlers = importer.OPENING
            findings += [
                ("opening kind brought in twice", f"imports.{kind} brings the opening position in and is "
                 "not in importer.OPENING, so nothing asks whether it is already in.")
                for kind in importer.KINDS if kind.startswith("open") and kind not in handlers]
        for kind, handler in handlers.items():
            if "once_only(" not in inspect.getsource(handler):
                findings.append((
                    "opening kind brought in twice",
                    f"imports.{kind} ({handler.__name__}) writes without once_only(): the same file "
                    "run twice counts the opening position twice.",
                ))
        return findings

    # What the books' setting decides for every kind that posts the opening position; the flag of the
    # same name is only a second look, asked by importer.opening_position() and nowhere else.
    OPENING_FLAGS = ("date", "against")

    def opening_kinds_read_their_own_flags(self, text=None):
        """
        An import handler that reads the day or the account from its flag, not from the books' setting.

        Opening balances and the asset register were held to the day the books opened;
        opening stock read `options["date"]` and came in on the 10th into books that opened on
        the 1st (O529); open invoices read `options["against"]` and stood against share capital
        (O530). `importer.run()` asks `opening_position()` once for every kind that
        posts the opening position and hands the handler `options["opened_on"]` and
        `options["opening_account"]`; a handler in
        apps/imports that reads the flag itself is the next kind written without the check.
        """
        import inspect
        import re

        from apps.imports import cutover, importer

        if text is None:
            text = "".join(inspect.getsource(module) for module in (importer, cutover))
            text = text.replace(inspect.getsource(importer.opening_position), "")
        flags = "|".join(self.OPENING_FLAGS)
        return [
            ("opening kind reading its own flag",
             f"apps/imports reads options[{found.group(2)!r}] ({found.group(0)}): the books' setting decides "
             "it (importer.opening_position), and the handler reads what run() hands it.")
            for found in re.finditer(rf"""options(?:\[|\.get\()\s*(["'])({flags})\1""", text)]

    def kept_settings_read_live(self, labels, sources):
        """
        A field a record keeps from a related one, read through the relation instead.

        A fixed asset's disposal read its category's accounts as they stood that
        day: the category moved to new ones, and the disposal took 12,000 off an
        account that never held the lathe while the old plant account kept it for
        good. The asset now keeps what it stands on, and says so in `KEPT_FROM`
        ({relation: (field, ...)}); reading one of those through the relation is
        reading what the next record gets. Any record that keeps copies can
        declare them and be held to it.
        """
        findings = []
        code = "\n".join(non_test_text({path: text for path, text in sources[label].items()
                                        if "migrations" not in path.parts}) for label in OUR_APPS)
        for label in labels:
            for model in django_apps.get_app_config(label).get_models():
                for relation, names in (getattr(model, "KEPT_FROM", None) or {}).items():
                    for name in names:
                        # Its key read as well (the relation, then the field with _id): the same setting read live.
                        for match in re.finditer(rf"\.{relation}\.{name}(_id)?\b", code):
                            line = code[:match.start()].count("\n") + 1
                            findings.append((
                                "kept setting read live",
                                f"{label}.{model.__name__} keeps its own {name}, but "
                                f"`{code.splitlines()[line - 1].strip()[:90]}` reads its {relation}'s.",
                            ))
        return findings + self._kept_read_through_a_name(labels, sources) + self._printed_from_live_settings(
            labels, sources)

    # The settings a page reads as they stand: the plant's GST registration and the company. The base currency is
    # the books', not what the page was issued as.
    LIVE_SETTINGS = re.compile(r"\bGstSettings\.active\(\)|\bCompany\.get\(\)(?!\.base_currency\b)")

    def _printed_from_live_settings(self, labels, sources):
        """
        A printout of a record that keeps what it was issued as, reading the settings as they stand instead.

        A self-invoice printed the plant's GSTIN from GstSettings.active() and the letterhead from the company
        as they stood on the day it was printed: a GSTIN changed in 2027 reprinted SI-2026-00001 with the new
        one (O552). No relation is read, so KEPT_FROM cannot name it; a record names the functions that print
        it (`PRINTED_BY`), and any of them reading a live setting is reading what the next record gets.
        """
        findings = []
        for label in labels:
            printers = {name: model for model in django_apps.get_app_config(label).get_models()
                        for name in getattr(model, "PRINTED_BY", ())}
            if not printers:
                continue
            for path, text in sources[label].items():
                if "test" in path.name or "migrations" in path.parts:
                    continue
                for fn in ast.walk(ast.parse(text)):
                    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name in printers:
                        for match in self.LIVE_SETTINGS.finditer(self._code(fn)):
                            findings.append((
                                "kept setting read live",
                                f"{printers[fn.name]._meta.label} keeps what it was issued as, but "
                                f"{label}.{path.stem}.{fn.name} prints `{match.group(0)}` as it stands.",
                            ))
        return findings

    def _kept_read_through_a_name(self, labels, sources):
        """
        The same read, through a name for the relation rather than the record: `section.payable_account`.

        A TCS collection credited 2290, its section was moved to 2291, and the challan and the credit
        note's give-back both read `section.payable_account` as it stood: 2290 kept 1,062.00 for good
        and 2291 went to -1,062.00 (review F3). The section reached them as a parameter, never as
        `.section.`, so the read above did not see it. Read at the event is right, and the function
        that records the keeping model is the event; any other function reading it is a finding.
        """
        keepers = [(model, relation, name) for label in labels
                   for model in django_apps.get_app_config(label).get_models()
                   for relation, names in (getattr(model, "KEPT_FROM", None) or {}).items() for name in names]
        if not keepers:
            return []
        # Every model keeping a field is an event that may read it, whatever labels are asked about.
        every_keeper = [(model, relation, name) for label in OUR_APPS
                        for model in django_apps.get_app_config(label).get_models()
                        for relation, names in (getattr(model, "KEPT_FROM", None) or {}).items() for name in names]
        findings = set()
        for label in OUR_APPS:
            for path, text in sources[label].items():
                if "test" in path.name or "migrations" in path.parts:
                    continue
                for fn in ast.walk(ast.parse(text)):
                    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    body = self._code(fn)
                    for model, relation, name in keepers:
                        if not re.search(rf"(?<![\w.]){relation}\.{name}(_id)?\b", body):
                            continue
                        # The function a keeper names as the event that reads it (KEPT_BY): the one place it is read.
                        if fn.name in getattr(model, "KEPT_BY", ()):
                            continue
                        # The event that records it, or a sibling keeping the same field: read once and kept.
                        if any(re.search(rf"\b{other.__name__}(\.objects\.create)?\(", body)
                               for other, kept_relation, kept_name in every_keeper
                               if (kept_relation, kept_name) == (relation, name)):
                            continue
                        findings.add((
                            "kept setting read live",
                            f"{model._meta.label} keeps its own {name}, but {label}.{path.stem}.{fn.name} reads "
                            f"`{relation}.{name}` as it stands.",
                        ))
        return sorted(findings)

    # The parameters a helper is handed its day in.
    DAY_PARAMETERS = {"on_date", "day", "date", "entry_date", "when"}

    def _posting_helpers(self, sources):
        """
        {name: module} of the module-level functions that reverse or post an entry on a day they are handed and
        do not ask correction_date() themselves, or call one that does so (O580). A step that takes `on_date` and
        calls one posts through it: withdrawing a discount went through settlement.withdraw_discount, and
        corrections_dated_without_the_rule, reading the step alone, never saw it post (O256). A helper that asks
        the rule itself dates its callers' entries, and is not one.
        """
        functions = []
        for files in sources.values():
            for path, text in files.items():
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                functions += [(fn.name, path.stem, self._code(fn), {arg.arg for arg in fn.args.args + fn.args.kwonlyargs})
                              for fn in ast.parse(text).body if isinstance(fn, ast.FunctionDef)]
        askers = self._rule_askers(sources)
        asks = self._calls_to(askers)
        dated = [(name, stem, code) for name, stem, code, args in functions
                 if self.DAY_PARAMETERS & args and not self._asks_the_rule(code, asks)]
        helpers = {name: stem for name, stem, code in dated if self.REVERSES.search(code) or self.POSTS.search(code)}
        while True:  # a helper that posts only through another helper is one too
            calls = self._calls_to(helpers)
            more = {name: stem for name, stem, code in dated
                    if name not in helpers and calls is not None and calls.search(code)}
            if not more:
                return helpers
            helpers.update(more)

    @staticmethod
    def _calls_to(functions):
        """A pattern matching a call to any of {name: module}, bare or through its module."""
        return re.compile("|".join(rf"(?<![\w.])(?:{re.escape(stem)}\.)?{re.escape(name)}\("
                                   for name, stem in sorted(functions.items()))) if functions else None

    @staticmethod
    def _asks_the_rule(code, asks):
        """Whether code asks correction_date(), itself or through a module function that does (asks)."""
        return "correction_date(" in code or "run_date(" in code or bool(asks and asks.search(code))

    def _rule_askers(self, sources):
        """
        {name: module} of the module-level functions that ask correction_date() (or run_date()), themselves or
        through another that does: purchasing.tds.deduct dates its entry by due_on(), which asks it, and
        challans.void_challan asks it for GstCashPayment.void (O580).
        """
        functions = []
        for files in sources.values():
            for path, text in files.items():
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                functions += [(fn.name, path.stem, self._code(fn)) for fn in ast.parse(text).body
                              if isinstance(fn, ast.FunctionDef)]
        askers = {name: stem for name, stem, code in functions if self._asks_the_rule(code, None)}
        while True:
            calls = self._calls_to(askers)
            more = {name: stem for name, stem, code in functions
                    if name not in askers and calls is not None and calls.search(code)}
            if not more:
                return askers
            askers.update(more)

    # -- shape 1: a correction dated before what it corrects, or ahead ------
    # Steps that reverse an entry on a day they are given and do not yet ask
    # correction_date(), with why. Each is a step another fix owns; the list
    # only shrinks, as a step moved onto the rule makes its line stale.
    DATED_ELSEWHERE = {
        "accounting.RealisedOnItsOwnDay.release_exchange_difference":
            "dated on the payment's void, which Payment.void asked of both refusals, or on the day the "
            "difference was realised when that came later: a void is never refused for it",
        "gst.SelfInvoice.issue":
            "an issue, not a correction: day_that_has_come() refuses a day to come, and a day before the supply "
            "was received is refused in words (Rule 47A); take_credit() posts on that day",
    }

    # A link by which a record names what it corrects, answers or sends back. A `receipt_line` is one only on a
    # return's line: on a bill of entry's it names what the duty is paid on.
    CORRECTING_LINK = re.compile(r"^(reverses|reverses_line|returns_line|returned_by|returned_payment|credits|"
                                 r"credits_line|debits|debits_line|reversed_step|replaces|cancelled_by|returned)$")

    # Each such link with the step that dates the record against what the link names ("Class.method", whose
    # code asks correction_date()), or why nothing does. A new link is reported until it is named here.
    CORRECTION_LINKS = {
        "accounting.BankCutOffItem.cancelled_by":
            "not dated here: the cancelling entry is a journal of its own, and cancel() asks that it falls on "
            "or after the cut-off the item stood outstanding at",
        "accounting.BankStatementLine.returned_payment":
            "not dated here: the bank's statement says the day it took the payment back, and match() refuses "
            "a line dated before the payment",
        "accounting.JournalEntry.reverses": "JournalEntry.create_reversal",
        "hr.SalaryTransfer.returned_by": "SalaryTransfer.return_transfer",
        "inventory.StockTransferStep.reversed_step":
            "not dated here: a hop back is made at the moment the transfer is cancelled, and a transfer posts "
            "no entry",
        "inventory.Weighing.replaces":
            "not dated here: a weighing taken again moves nothing and is dated by the scale",
        "manufacturing.CustomerMaterialReturnLine.receipt_line": "CustomerMaterialReturn.post",
        "manufacturing.MaterialIssueLine.returns_line": "MaterialIssueLine._check_return",
        "manufacturing.RollMount.returned": "MaterialIssueLine._check_return",
        "purchasing.Bill.debits": "Bill._check_against_its_bill",
        "purchasing.BillLine.debits_line": "Bill._check_against_its_bill",
        "purchasing.GoodsReceipt.reverses": "GoodsReceipt.post",
        "purchasing.GoodsReceiptLine.reverses_line": "GoodsReceipt.post",
        "sales.Delivery.replaces": "Delivery.post",
        "sales.Delivery.reverses": "Delivery.post",
        "sales.DeliveryLine.reverses_line": "Delivery.post",
        "sales.Invoice.credits": "Invoice._check_against_its_original",
        "sales.Invoice.debits": "Invoice._check_against_its_original",
        "sales.InvoiceLine.credits_line": "Invoice._check_against_its_original",
        "sales.InvoiceLine.debits_line": "Invoice._check_against_its_original",
    }

    def correction_links_undated(self, labels, sources, links=None):
        """
        A record that names what it corrects by a link, dated by no step that asks correction_date().

        corrections_dated_without_the_rule reads steps that take `on_date`. A record dated by a field of its
        own is not one: a return to vendor typed in the admin posted ten days before its receipt (O647), a
        customer-material return and a return to stores the same (O655, O656), and a salary transfer was
        returned by a receipt dated before it was paid (O658). Each such link names the step that dates it
        here, and that step asks the rule, itself or through a module function that does; or the map says why
        nothing does. What a check cannot see: a link of another name, and a step that asks the rule of a day
        other than the record's.
        """
        if links is None:
            links = {}
            for label in labels:
                for model in django_apps.get_app_config(label).get_models():
                    for field in model._meta.concrete_fields:
                        if field.is_relation and (self.CORRECTING_LINK.match(field.name) or (
                                field.name == "receipt_line" and "Return" in model.__name__)):
                            links[f"{label}.{model.__name__}.{field.name}"] = field
        asks = self._calls_to(self._rule_askers(sources))
        steps = {}
        for label in labels:
            for path, text in sorted(sources.get(label, {}).items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                for cls in (node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.ClassDef)):
                    for fn in (node for node in cls.body if isinstance(node, ast.FunctionDef)):
                        steps[f"{label}.{cls.name}.{fn.name}"] = self._code(fn)
        findings = []
        for key in sorted(links):
            dated_by = self.CORRECTION_LINKS.get(key)
            if dated_by is None:
                findings.append(("correction link undated", f"{key} names what its record corrects, and no step "
                                 "that dates the record against it is named in CORRECTION_LINKS: name the step "
                                 "that asks correction_date() of it, or say why nothing does."))
                continue
            if dated_by.startswith("not dated here"):
                continue
            code = steps.get(f"{key.split('.')[0]}.{dated_by}")
            if code is None:
                findings.append(("correction link undated", f"{key} is dated by {dated_by}, which "
                                 f"{key.split('.')[0]} does not define."))
            elif not self._asks_the_rule(code, asks):
                findings.append(("correction link undated", f"{key} is dated by {dated_by}, which never asks "
                                 "correction_date(): before what it corrects, or on a day to come, the record "
                                 "and what it names disagree."))
        findings += [("stale exemption", f"{key} is in CORRECTION_LINKS but is no longer a link that names a "
                                         "correction.")
                     for key in sorted(set(self.CORRECTION_LINKS) - set(links)) if key.split(".")[0] in labels]
        return findings

    # An entry is taken back by create_reversal(), or written by hand
    # naming the entry it undoes: the landed-cost release posts its own.
    REVERSES = re.compile(r"\.create_reversal\(|\b(reverses|undoing)=")
    # Or posts one afresh: a write-off, a claim credited, a discount taken, money held drawn
    # down. Nothing is taken back, and it is dated anywhere all the same.
    POSTS = re.compile(r"\bJournalEntry\.objects\.create\(|\bpost_drawdown\(|\bpost_settlement_fx\(|\.post\(")

    # -- calls followed across modules (O259) --------------------------------
    @staticmethod
    def _module_of(path):
        parts = list(Path(path).with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)

    def _call_graph(self, labels, sources):
        """
        Every function of `labels`, with each call it makes and, where it can
        be told from the text, the function that call means.

        A call is resolved when it names a function of these sources by
        something imported or defined at module level: `f()` for a function
        defined or imported (`from x import f`, relative or through a
        module that re-exports it), `mod.f()` for an imported module,
        `Cls.m()` for a class defined or imported, and `obj.m()` where
        `obj` is a name the function assigns once, from `Cls(...)` or
        `Cls.objects.create(...)`, and `m` is defined on `Cls` itself.
        Anything else, `self.m()`, an inherited method and an object handed
        in included, is left unresolved (None): which `post` it means
        depends on the object, and nothing here guesses. A resolved
        call that leaves these sources (Django's, the standard library's)
        resolves to "outside".

        Returns ({key: (label, path, module, function, qualified)}, {key: [(name, line, target)]}),
        a key being (module, qualified name). Kept for the next check asked of the same sources.
        """
        kept = getattr(self, "_graph_kept", None)
        if kept is not None and kept[0] == tuple(labels) and kept[1] is sources:
            return kept[2]
        graph = self._build_call_graph(labels, sources)
        self._graph_kept = (tuple(labels), sources, graph)
        return graph

    def _build_call_graph(self, labels, sources):
        trees, defined, imports = {}, {}, {}
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                module = self._module_of(path)
                tree = ast.parse(text)
                trees[module] = (label, path, tree)
                qualified = self._qualified(tree)
                defined[module] = {
                    "functions": {node.name for node in tree.body
                                  if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))},
                    "classes": {node.name: {qualified[member].split(".", 1)[1] for member in node.body
                                            if member in qualified}
                                for node in tree.body if isinstance(node, ast.ClassDef)},
                }
                imports[module] = self._imports_in(module, tree.body, path)
        known = set(trees)

        def definition(module, name, depth=0):
            """('function'|'class'|'module', module, name) for `name` as `module` sees it, or None."""
            if f"{module}.{name}" in known:
                return ("module", f"{module}.{name}", None)
            if module not in known or depth > 5:
                return None
            if name in defined[module]["functions"]:
                return ("function", module, name)
            if name in defined[module]["classes"]:
                return ("class", module, name)
            seen = imports[module].get(name)
            if seen is None:
                return None
            return target_of(seen, depth + 1)

        def target_of(seen, depth=0):
            kind, where, name = seen
            if kind == "module":
                return ("module", where, None) if where in known else None
            if f"{where}.{name}" in known:
                return ("module", f"{where}.{name}", None)
            if where not in known:
                return None
            return definition(where, name, depth)

        def made_from(module, value, visible):
            """(module, Class) of our sources that `value` builds, or None."""
            if not isinstance(value, ast.Call):
                return None
            func = value.func
            if isinstance(func, ast.Attribute) and func.attr == "create" and isinstance(func.value, ast.Attribute) \
                    and func.value.attr == "objects":
                func = func.value.value
            if not isinstance(func, ast.Name):
                return None
            found = target_of(visible[func.id]) if func.id in visible else (
                ("class", module, func.id) if func.id in defined[module]["classes"] else None)
            return (found[1], found[2]) if found and found[0] == "class" else None

        def built(module, fn, visible):
            """{name: (module, Class)} for each name `fn` binds once, to a new object of a class of ours."""
            bound, made = {}, {}
            for node in ast.walk(fn):
                targets = []
                if isinstance(node, ast.Assign):
                    targets = node.targets
                elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.For, ast.AsyncFor, ast.NamedExpr)):
                    targets = [node.target]
                elif isinstance(node, (ast.With, ast.AsyncWith)):
                    targets = [item.optional_vars for item in node.items if item.optional_vars is not None]
                for target in targets:
                    for name in ast.walk(target):
                        if isinstance(name, ast.Name):
                            bound[name.id] = bound.get(name.id, 0) + 1
                            if isinstance(node, ast.Assign) and target is name:
                                made[name.id] = made_from(module, node.value, visible)
            for argument in ast.walk(fn.args):
                if isinstance(argument, ast.arg):
                    bound[argument.arg] = bound.get(argument.arg, 0) + 1
            return {name: cls for name, cls in made.items() if cls is not None and bound[name] == 1}

        def resolve(module, call, visible, objects=None):
            """The key a call means, "outside" for one that leaves these sources, or None."""
            func = call.func
            if isinstance(func, ast.Name):
                if func.id in visible:
                    found = target_of(visible[func.id])
                    if found is None:
                        return "outside" if visible[func.id][1] not in known else None
                elif func.id in defined[module]["functions"]:
                    found = ("function", module, func.id)
                else:
                    return None
                return (found[1], found[2]) if found[0] == "function" else None
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                owner = func.value.id
                if owner in ("self", "cls"):
                    return None
                if objects and owner in objects:
                    cls_module, cls = objects[owner]
                    method = func.attr in defined[cls_module]["classes"][cls]
                    return (cls_module, f"{cls}.{func.attr}") if method else None
                if owner in visible:
                    found = target_of(visible[owner])
                    if found is None:
                        return "outside" if visible[owner][1] not in known else None
                elif owner in defined[module]["classes"]:
                    found = ("class", module, owner)
                else:
                    return None
                if found[0] == "module":
                    inner = definition(found[1], func.attr)
                    return (inner[1], inner[2]) if inner and inner[0] == "function" else None
                if found[0] == "class" and func.attr in defined[found[1]]["classes"][found[2]]:
                    return (found[1], f"{found[2]}.{func.attr}")
            return None

        functions, calls = {}, {}
        for module, (label, path, tree) in trees.items():
            qualified = self._qualified(tree)

            def visit(scope, visible):
                for node in ast.iter_child_nodes(scope):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        inner = dict(visible)
                        inner.update(self._imports_in(module, ast.walk(node), path))
                        key = (module, qualified[node])
                        functions[key] = (label, path, module, node, qualified[node])
                        objects = built(module, node, inner)
                        calls[key] = [(self._called(call), call.lineno, resolve(module, call, inner, objects))
                                      for call in ast.walk(node) if isinstance(call, ast.Call)]
                        visit(node, inner)
                    elif isinstance(node, ast.ClassDef):
                        visit(node, visible)
            visit(tree, imports[module])
        return functions, calls

    def _imports_in(self, module, statements, path):
        """{alias: ('module', dotted, None) | ('name', dotted module, name)} for the imports among `statements`."""
        package = module.split(".") if Path(path).name == "__init__.py" else module.split(".")[:-1]
        found = {}
        for node in statements:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        found[alias.asname] = ("module", alias.name, None)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    stem = package[:len(package) - (node.level - 1)] if node.level > 1 else package
                    base = ".".join(stem + ([node.module] if node.module else []))
                for alias in node.names:
                    if alias.name != "*":
                        found[alias.asname or alias.name] = ("name", base, alias.name)
        return found

    def _followed(self, functions, calls, direct):
        """
        The keys of `functions` that make one of the `direct` calls, or a call
        that means one that does: a resolved call by its target, however far,
        an unresolved one by its bare name among the functions of its own
        module (which `post` an `obj.post()` means is not told, so any `post`
        of that module counts, as before O259).
        """
        marked = set()
        grew = True
        while grew:
            grew = False
            local = {}
            for module, qualified in marked:
                local.setdefault(module, set()).add(qualified.rsplit(".", 1)[-1])
            for key, made in calls.items():
                if key in marked:
                    continue
                if any(self._means(key, call, direct, marked, local) for call in made):
                    marked.add(key)
                    grew = True
        return marked

    @staticmethod
    def _means(key, call, direct, marked, local):
        name, _line, target = call
        if name in direct:
            return True
        if target is None:
            return name in local.get(key[0], ())
        return target != "outside" and target in marked

    @staticmethod
    def _qualified(tree):
        """Each function of `tree` by its name with its class's ("Class.method"), so two posts of one file differ."""
        names = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        names[member] = f"{node.name}.{member.name}"
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node not in names:
                names[node] = node.name
        return names

    @staticmethod
    def _code(fn):
        """A function's statements, its docstring left out: a docstring that names a call is not the call."""
        body = fn.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            body = body[1:]
        return "\n".join(ast.unparse(statement) for statement in body)

    def corrections_dated_without_the_rule(self, labels, sources):
        """
        A step that reverses or posts an entry on the day it is given, never asking correction_date().

        A lathe bought on 1 January was disposed of on 15 December before, and its
        capitalisation undone on 1 December: the plant account stood at -12,000 over the
        year end. Dated on a day still to come, a correction has the document read done
        while the books do not. apps.core.models.correction_date() refuses both, and a step
        that takes `on_date` and reverses an entry asks it, or says here why not.

        A correction that posts afresh rather than reversing is the same shape: a write-off
        dated 20 August of an invoice of 10 September left receivables at -1,000 on
        31 August, and the check, looking only for reversals, could not see it.
        """
        findings, exempted = [], set()
        calls = self._calls_to(self._posting_helpers(sources))
        asks = self._calls_to(self._rule_askers(sources))
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                for cls in (node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.ClassDef)):
                    for fn in (node for node in cls.body if isinstance(node, ast.FunctionDef)):
                        code = self._code(fn)
                        reverses = self.REVERSES.search(code)
                        helper = calls.search(code) if calls and not reverses and not self.POSTS.search(code) \
                            else None
                        if "on_date" not in {arg.arg for arg in fn.args.args + fn.args.kwonlyargs} \
                                or not (reverses or self.POSTS.search(code) or helper) \
                                or self._asks_the_rule(code, asks):  # run_date(): a schedule's run asks it there
                            continue
                        key = f"{label}.{cls.name}.{fn.name}"
                        if key in self.DATED_ELSEWHERE:
                            exempted.add(key)
                            continue
                        how = ("reverses an entry" if reverses else
                               f"posts an entry through {helper.group(0).rstrip('(')}()" if helper else "posts an entry")
                        findings.append((
                            "correction dated anywhere",
                            f"{key} ({path.name}:{fn.lineno}) {how} on the day it is given and never asks "
                            "correction_date(): before what it corrects, or on a day to come, the document and "
                            "the books disagree.",
                        ))
        findings += [("stale exemption", f"{key} is exempted from correction_date() but is no longer a step "
                                         "that needs it.")
                     for key in sorted(set(self.DATED_ELSEWHERE) - exempted) if key.split(".")[0] in labels]
        return findings

    # Where an earlier entry booked its other side, read to put something back there: the sign that a fresh
    # entry takes back rather than records anew.
    BOOKED_BESIDE = re.compile(r"\bbooked_beside\(")

    def take_backs_unmarked(self, labels, sources):
        """
        A fresh entry that takes back an earlier one, posted outside apps.core.models.takes_back (O363).

        An account or cost centre switched off takes nothing new (O283), and what takes something back is let
        through: a reversal by its `reverses`, anything else only under the marker. A write-off recovered
        whole is its entry reversed and went through; what a credit note left of it was a fresh entry to the
        bad-debt account the write-off booked, and was refused there once that account was switched off.

        Seen here by booked_beside(), a fresh entry sent where an earlier entry booked its other side. The
        function is marked, or every function that calls it is. What a check cannot see: a take-back that
        finds its account some other way (a recorded posted_account read back), or is reached through a caller
        two steps up. Those are marked by reading them (the 70 steps fix_money2 marked by name).
        """
        found = {}
        for label in labels:
            for path, text in sorted(sources[label].items()):
                if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
                    continue
                tree = ast.parse(text)
                names = self._qualified(tree)
                for fn, qualified in names.items():
                    code = self._code(fn)
                    marked = any("takes_back" in ast.unparse(decorator) for decorator in fn.decorator_list)
                    if not marked and self.BOOKED_BESIDE.search(code) and "JournalEntry.objects.create(" in code:
                        found[fn.name] = (f"{label}.{qualified} ({path.name}:{fn.lineno})", fn)
        if not found:
            return []
        everywhere = [(code, marked) for label in OUR_APPS for path, text in sorted(sources.get(label, {}).items())
                      if "test" not in path.name and "migrations" not in path.parts
                      for fn in self._qualified(ast.parse(text))
                      for code, marked in [(self._code(fn), any("takes_back" in ast.unparse(d) for d in fn.decorator_list))]]
        findings = []
        for name, (where, _fn) in sorted(found.items()):
            callers = [marked for code, marked in everywhere if re.search(rf"\b{name}\(", code)]
            if callers and all(callers):
                continue
            findings.append((
                "take-back unmarked",
                f"{where} posts a fresh entry where an earlier one booked its other side, and neither it nor every "
                "caller of it is @takes_back: against an account switched off since, the take-back is refused while "
                "the whole of it, reversed, goes through. Mark it.",
            ))
        return findings

    # -- shape 1: money through a bank that a statement cannot be matched to --
    def sign_in_writes_unmarked(self):
        """
        A model a sign-in, a sign-out or a session's refresh writes that does not say it is no business record
        (O257, review_lockfirst F1). Every save of a row that stood and every delete takes the company's numbering
        row first unless the model is numbering_exempt: signing out waited the whole of a pay run on the session's
        delete. So does every bulk update (O384, apps.core.apps.bulk_update), every select_for_update() (O382,
        apps.core.apps.row_lock) and every insert of a row with a unique key beyond its pk (O378, saved or
        apps.core.apps.bulk_insert). Driven for real, in a transaction rolled back: a login made, signed in over an
        open session, a page read, signed out, its password changed (end_sessions).
        """
        import uuid

        from django.contrib.auth import get_user_model
        from django.db import transaction
        from django.db.models.signals import m2m_changed, pre_delete, pre_save
        from django.test import Client

        from apps.core.apps import (bulk_insert, bulk_update, inserted_behind_the_numbering_row, numbering_exempt,
                                    row_lock)

        from django.db import connection

        if "auth_user" not in connection.introspection.table_names():
            # No database built here (the gate's audit lane): drive it on a throwaway one, its tables made
            # straight from the models, as the fast test settings make them.
            settings_dict = connection.settings_dict
            test = settings_dict.setdefault("TEST", {})
            before = test.get("MIGRATE", True)
            test["MIGRATE"] = False
            name = connection.creation.create_test_db(verbosity=0, autoclobber=True, serialize=False)
            try:
                return self.sign_in_writes_unmarked()
            finally:
                connection.creation.destroy_test_db(name, verbosity=0)
                test["MIGRATE"] = before
        written = set()

        def note(sender, **kwargs):
            # What the hook holds for (apps.core.apps): a row with its key saved, a delete, a link changed, a bulk
            # update, a lock, an insert of a row with a unique key. A fresh insert of a row with none takes no
            # hold, so a first sign-in that makes only such rows waits for nothing.
            instance, action = kwargs.get("instance"), kwargs.get("action")
            if action is not None and action not in ("pre_add", "pre_remove", "pre_clear"):
                return
            if action is None and kwargs.get("signal") is pre_save and getattr(instance, "pk", None) is None and \
                    not inserted_behind_the_numbering_row(sender):
                return
            written.add(sender)

        class Rollback(Exception):
            pass

        password = uuid.uuid4().hex + "Aa1!"
        try:
            with transaction.atomic():
                user = get_user_model().objects.create_user(username=f"audit-{uuid.uuid4().hex[:12]}",
                                                            password=password)
                for signal in (pre_save, pre_delete, m2m_changed, bulk_update, row_lock, bulk_insert):
                    signal.connect(note, weak=False, dispatch_uid=("audit-sign-in", signal))
                try:
                    client = Client(HTTP_HOST="localhost")
                    session = client.session
                    session["seen"] = 1
                    session.save()
                    client.cookies["sessionid"] = session.session_key
                    client.post("/accounts/login/", {"username": user.username, "password": password})
                    client.get("/api/core/me/")
                    client.post("/accounts/logout/")
                    from apps.core.second_factor import end_sessions

                    end_sessions(user)
                finally:
                    for signal in (pre_save, pre_delete, m2m_changed, bulk_update, row_lock, bulk_insert):
                        signal.disconnect(dispatch_uid=("audit-sign-in", signal))
                raise Rollback
        except Rollback:
            pass
        return [("sign-in writes a business record",
                 f"{model._meta.label} is written or locked by a sign-in, a sign-out or a session's refresh and is "
                 "not numbering_exempt: each waits behind the company's numbering row for the whole of a posting "
                 "(O257). Give the class a numbering_exempt reason, or keep the write or the lock off the sign-in "
                 "path.")
                for model in sorted(written, key=lambda m: m._meta.label) if not numbering_exempt(model)]

    def plain_for_update(self, labels, sources):
        """
        A row lock that is FOR UPDATE where FOR NO KEY UPDATE serves (O257).

        PostgreSQL checks a deferred foreign key at COMMIT by FOR KEY SHARE on the row it names, and
        FOR UPDATE makes that wait. A quote accepted holding the company's numbering row until it
        committed, its order naming a revenue account, deadlocked with an invoice posting that held
        the account FOR UPDATE and then asked for a number. A lock that serialises a decision takes
        select_for_update(no_key=True), and lock_rows() does; FOR UPDATE stays only for a row about to
        be deleted, in a delete() (lock_rows(..., deleting=True), row_lock_query(..., no_key=False)).
        Django's update_or_create() locks the row it finds FOR UPDATE, unseen by a search for
        select_for_update (O379): apps.core.models.update_or_create_held() is it under FOR NO KEY UPDATE.
        """
        findings = []
        for label in labels:
            for path, text in sorted(sources.get(label, {}).items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                tree = ast.parse(text)
                for function in (node for node in ast.walk(tree)
                                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
                    if function.name in ("delete", "row_lock_query", "lock_rows"):
                        continue
                    for call in (node for node in ast.walk(function) if isinstance(node, ast.Call)):
                        name = getattr(call.func, "attr", getattr(call.func, "id", None))
                        keywords = {k.arg: k.value for k in call.keywords}
                        plain = None
                        if name == "select_for_update":
                            value = keywords.get("no_key")
                            if not (isinstance(value, ast.Constant) and value.value is True):
                                plain = "select_for_update() without no_key=True"
                        elif name == "row_lock_query" and isinstance(keywords.get("no_key"), ast.Constant) \
                                and keywords["no_key"].value is False:
                            plain = "row_lock_query(..., no_key=False)"
                        elif name == "lock_rows" and isinstance(keywords.get("deleting"), ast.Constant) \
                                and keywords["deleting"].value is True:
                            plain = "lock_rows(..., deleting=True)"
                        elif name == "update_or_create":
                            # Django's takes a plain select_for_update() inside (O379): update_or_create_held().
                            plain = "update_or_create(), whose lock is FOR UPDATE (use update_or_create_held())"
                        if plain:
                            findings.append((
                                "plain FOR UPDATE",
                                f"{label} {path.name}:{call.lineno} {function.name}() takes {plain}, outside a "
                                "delete(): FOR UPDATE makes a deferred foreign-key check of a row inserted "
                                "elsewhere wait, which deadlocked against the numbering row (O257). Take FOR NO "
                                "KEY UPDATE, or lock in the delete() that deletes the row.",
                            ))
        return findings

    def numbers_kept_past_a_rollback(self, labels, sources):
        """
        A document number taken onto the object in hand where a rollback does not give it back (O380).

        The sequence rolls back with the step that failed, and the next document takes that number; the object
        still holding it, saved again, skipped numbering (`if not self.number`) and carried a number another
        document had since taken. @serialised and @numbered_in_one_transaction give it back on the way out
        (gives_back_its_number); a save() under a bare @transaction.atomic did not. A self.<field> =
        ...next_for(...) or next_value(...) is reported unless its method has one of those, or it stands in a
        `with gives_back_its_number(...)`, or the method is a private helper every caller of which in its class
        has one.
        """
        givers = {"serialised", "numbered_in_one_transaction"}

        def gives_back(function):
            return any((getattr(d.func, "id", getattr(d.func, "attr", None)) if isinstance(d, ast.Call)
                        else getattr(d, "id", getattr(d, "attr", None))) in givers
                       for d in function.decorator_list)

        def numbers_self(node):
            if not isinstance(node, ast.Assign):
                return False
            if not any(isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self"
                       for t in node.targets):
                return False
            return any(isinstance(c, ast.Call) and getattr(c.func, "attr", None) in ("next_for", "next_value")
                       for c in ast.walk(node.value))

        def unguarded(function):
            """The lines numbering self outside a `with gives_back_its_number(...)` in `function`."""
            lines = []

            def walk(node, guarded):
                if isinstance(node, ast.With) and any(
                        isinstance(item.context_expr, ast.Call)
                        and getattr(item.context_expr.func, "id", getattr(item.context_expr.func, "attr", None))
                        == "gives_back_its_number" for item in node.items):
                    guarded = True
                if numbers_self(node) and not guarded:
                    lines.append(node.lineno)
                for child in ast.iter_child_nodes(node):
                    if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        walk(child, guarded)

            for statement in function.body:
                walk(statement, False)
            return lines

        findings = []
        for label in labels:
            for path, text in sorted(sources.get(label, {}).items()):
                if "test" in path.name or "migrations" in path.parts:
                    continue
                tree = ast.parse(text)
                for owner in (node for node in ast.walk(tree) if isinstance(node, (ast.ClassDef, ast.Module))):
                    methods = {node.name: node for node in owner.body
                               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
                    for name, function in methods.items():
                        if gives_back(function):
                            continue
                        lines = unguarded(function)
                        if not lines:
                            continue
                        callers = [caller for caller in methods.values() if any(
                            isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                            and call.func.attr == name and isinstance(call.func.value, ast.Name)
                            and call.func.value.id == "self" for call in ast.walk(caller))]
                        if name.startswith("_") and callers and all(gives_back(caller) for caller in callers):
                            continue
                        findings += [(
                            "number kept past a rollback",
                            f"{label} {path.name}:{line} {name}() numbers the object in hand outside "
                            "@serialised or @numbered_in_one_transaction: rolled back, the sequence gives the "
                            "number to the next document and this object keeps it, so a retry carries a number "
                            "another document holds (O380). Decorate the method, or number inside "
                            "`with gives_back_its_number(self)`.",
                        ) for line in lines]
        return findings

    # Reads whether an account holds money, writes an entry, and moves no money through it: why each.
    MOVES_NO_MONEY_THROUGH_A_BANK = {
        "accounting.Restatement": "values a foreign-currency money account at a rate; the bank shows no line for it",
    }

    def bank_movements_unregistered(self, labels, sources):
        """
        A document that pays from a bank or cash account by an entry of its own, never registered.

        A TDS challan paid over from the bank was a journal entry, not a Payment, so its
        statement line could be explained only by posting it again: the bank went to
        -1,400 for 700 paid. A document that takes a money account
        (refuse_as_money_account) and writes an entry registers its entries with
        accounting.register_bank_movements(), by a function that names it, so a line is
        matched to them; Payment is what the statement matches already.
        """
        findings = []
        for label in labels:
            texts = {path: text for path, text in sources.get(label, {}).items()
                     if "test" not in path.name and "migrations" not in path.parts
                     and "management" not in path.parts}
            code = "\n".join(texts.values())
            registered = set(re.findall(r"register_bank_movements\((\w+)\)", code))
            named = "\n".join(ast.unparse(node) for text in texts.values() for node in ast.walk(ast.parse(text))
                              if isinstance(node, ast.FunctionDef) and node.name in registered)
            for path, text in sorted(texts.items()):
                for cls in (node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.ClassDef)):
                    body = ast.unparse(cls)
                    # Asked by refuse_as_money_account, or read off the account itself: a disposal paid into a bank
                    # (assets.FixedAsset, paid_into) asked `holds_money` and was registered with nothing.
                    takes_money = "refuse_as_money_account(" in body or ".holds_money" in body
                    if (label, cls.name) == ("accounting", "Payment") or not takes_money \
                            or "JournalEntry.objects.create(" not in body \
                            or f"{label}.{cls.name}" in self.MOVES_NO_MONEY_THROUGH_A_BANK:
                        continue
                    if not re.search(rf"\b{cls.name}\b", named):
                        findings.append((
                            "bank movement unregistered",
                            f"{label}.{cls.name} ({path.name}) pays through a money account by an entry of its own "
                            "and is not registered with register_bank_movements(): its statement line can only be "
                            "posted, and the books take it twice.",
                        ))
        return findings

    # A document a return reads whose journal entry is nullable (empty while a draft)
    # but which cannot post without one, so JournalEntry.post asks its period.
    POSTS_AN_ENTRY_EVERY_TIME = {
        "sales.Invoice": "post() refuses a total of nothing; a credit note posts its own entry",
        "purchasing.Bill": "post() refuses a bill of no value and always writes its entry",
        "accounting.Payment": "a check constraint keeps its amount above nothing; posting writes its entry",
        "sales.Delivery": "read by the e-way bill, which is made for a delivery already posted; no return lists it",
        "purchasing.GoodsReceipt": "read only for the day a reverse-charge supply was received (Rule 47A's thirty "
                                   "days); the self-invoice keeps that day as issued, and no return reads it",
        "hr.PayRun": "post() always writes its entry and posts it, and void() reverses it, so JournalEntry.post asks "
                     "the period both ways; read by the statutory calendar's PF, ESI and PT dues, not by a return",
    }

    # -- shape 1: a document reported without an entry, dated into a closed month --
    def reported_without_the_period(self, labels, sources):
        """
        A record a GST module reads that posts no entry and never asks the period.

        JournalEntry.post() refuses a closed month, so whatever posts an entry is held
        by it. A job-work challan posts none: issued on 15 May with May closed, the
        signed-off half-year's ITC-04 grew a challan, and nothing asked. Every model
        the gst app reads from another module either keeps a journal entry, or asks
        AccountingPeriod.refuse_closed() itself, or belongs to a document that does
        (a challan's line, through its challan).
        """
        from apps.accounting.models import JournalEntry

        def code_files(label):
            return {path: text for path, text in sources.get(label, {}).items()
                    if "test" not in path.name and "migrations" not in path.parts}

        # Every function and method, by app and name, with the module it is in.
        defined = {}
        for label in labels:
            for path, text in code_files(label).items():
                lines = text.splitlines()
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        body = textwrap.dedent("\n".join(lines[node.lineno - 1:node.end_lineno]))
                        defined.setdefault((label, node.name), []).append((path.stem, body))
        # The reverse accessors (`operation.outside_movements`) that reach a model by no name of its own.
        reached_by = {}
        for model in django_apps.get_models():
            for field in model._meta.get_fields():
                if field.is_relation and field.auto_created and not field.concrete:
                    reached_by.setdefault(field.get_accessor_name(), set()).add(field.related_model)

        # What the returns read: models imported into apps/gst by name, and those reached
        # from the functions it imports, through every function or method they call in
        # their own app (O158: ITC-04 reads OutsideMovement through jobwork.allocation()
        # and operation.outside_receipts(), and the first version of this check stopped
        # at the import).
        imported, todo = set(), []
        for path, text in sorted(code_files("gst").items()):
            for node in ast.walk(ast.parse(text)):
                if not isinstance(node, ast.ImportFrom) or not (node.module or "").startswith("apps."):
                    continue
                label = node.module.split(".")[1]
                if label != "gst" and label in labels:
                    for alias in node.names:
                        imported.add((label, alias.name))
                        todo.append((label, alias.name, node.module.split(".")[-1]))
        names = {model.__name__: model for model in django_apps.get_models()}
        followed = set()
        while todo:
            label, name, module = todo.pop()
            if (label, name) in followed:
                continue
            followed.add((label, name))
            bodies = [body for stem, body in defined.get((label, name), []) if module is None or stem == module]
            if len(bodies) != 1:
                continue  # a model, a constant, or a name too common to follow
            # The names its code uses, not every word of its text: "made" in a docstring reported
            # ProcessRoll, whose reverse accessor it is, and two docstrings were reworded to pass (O212).
            tree = ast.parse(bodies[0])
            words = ({node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
                     | {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)})
            for word in words:
                found = {names[word]} if word in names else reached_by.get(word, set())
                if len(found) == 1:
                    (model,) = found
                    if model._meta.app_label in labels:
                        imported.add((model._meta.app_label, model.__name__))
            for node in ast.walk(ast.parse(bodies[0])):
                if isinstance(node, ast.Call):
                    called = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                    if called and (label, called) in defined:
                        todo.append((label, called, None))

        def code_of(label):
            return non_test_text({path: text for path, text in sources.get(label, {}).items()
                                  if "migrations" not in path.parts})

        def issued(model):
            """A document is issued and withdrawn (posted, voided); a setting is neither."""
            return any(field.name in ("posted", "voided_at") for field in model._meta.concrete_fields)

        def asks(model):
            # An entry that is always there asks for it. One that may be left out (a
            # nullable journal entry: a value of nothing posts none) does not, unless
            # posting is known to refuse a document of no value.
            if any(field.is_relation and field.related_model is JournalEntry and not field.null
                   for field in model._meta.concrete_fields):
                return True
            if model._meta.label in self.POSTS_AN_ENTRY_EVERY_TIME:
                return True
            body = self._class_body(code_of(model._meta.app_label), model.__name__) or ""
            return "refuse_closed(" in body

        findings = []
        for label, name in sorted(imported):
            try:
                model = django_apps.get_model(label, name)
            except LookupError:
                continue  # a function or a constant, not a record
            if not issued(model):
                # A line is issued and withdrawn with its document; anything else is a setting.
                model = next((field.related_model for field in model._meta.concrete_fields
                              if field.many_to_one and not field.null and issued(field.related_model)
                              and field.related_model._meta.app_label == model._meta.app_label), None)
                if model is None:
                    continue
            if not asks(model):
                findings.append((
                    "reported without the period",
                    f"{label}.{name} is read by a GST return; {model.__name__} posts no entry and never asks "
                    "AccountingPeriod.refuse_closed(): issued or withdrawn in a closed month, that "
                    "month's return changes.",
                ))
        return findings

    @staticmethod
    def _method_body(body, name):
        """
        The text of one method inside a class body.

        The first version of this check looked for the word "immutable"
        anywhere in the class, which a class could pass by saying so in
        its docstring and doing nothing — the exact failure this codebase
        keeps making. It asks for the guard now: a save() that reads
        `posted` and raises.
        """
        match = re.search(rf"^([ \t]+)def {name}\(", body, re.M)
        if not match:
            return None
        indent = len(match.group(1))
        newline = body.find("\n", match.end())
        if newline == -1:
            return ""
        rest = body[newline + 1:]
        # The method ends at the next line indented no further than its own
        # `def`. Searching from inside the signature instead would match the
        # signature itself and hand back an empty body, which every guard
        # then fails to contain.
        following = re.search(rf"^[ \t]{{0,{indent}}}[^ \t\n]", rest, re.M)
        return rest[: following.start()] if following else rest

    @staticmethod
    def _class_body(code, name):
        match = re.search(rf"^class {name}[(:]", code, re.M)
        if not match:
            return None
        rest = code[match.start():]
        following = re.search(r"^class ", rest[1:], re.M)
        return rest[: following.start() + 1] if following else rest
