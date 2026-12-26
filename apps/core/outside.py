"""
Logins that belong to somebody outside the company: a customer's people on the portal (apps/portal, w3).

Core holds logins and imports no module built on it, yet the office must refuse such a login everywhere, and only
the module that makes them knows which logins are its. So that module says so here, from its `ready()`, as hr and
sales say what they know of parties (scoping.py):

    register_outside(OutsideKind subclass instance)

What follows for every login a kind holds, whatever its rights:

- **It reaches only its own pages** (fence, asked by second_factor.Gate before any view runs): the views that
  name its kind in `outside_accounts`, and the sign-in pages. Every other address answers 403 (an API's) or sends
  a page back to the kind's home: the office API, the office application, the station, the admin, the exports.
  Asked of the address, not of each view's permissions, so a view that lets in "anyone signed in" (notifications,
  saved filters, a record's notes and files) does not let in a customer's person; and a view added tomorrow is
  refused until it says it is theirs.
- **A password alone never signs it in** (second_factor.required): it is reached from the internet.
- **It enrols its second factor from outside the plant** only while its kind says it may (an invitation still
  standing): a customer's person never comes to the plant to enrol (second_factor.step).
- **It signs in at the pages only**: HTTP basic (second_factor.PasswordOnlyBasicAuthentication) and an API key
  (api_keys) refuse it.
- **It holds no role and no permission of its own**, and is not among the office's logins (users_api): the office
  keeps it where its kind keeps it.
"""

from django.http import HttpResponseForbidden, HttpResponseRedirect, JsonResponse

_KINDS = []

# Django's sign-in pages, by their names in config/urls.py and django.contrib.auth.urls: an outside login signs in,
# chooses its own password, gives its code and signs out where everyone does.
SIGN_IN_PAGES = frozenset({
    "login", "logout", "second-factor", "password_change", "password_change_done", "password_reset",
    "password_reset_done", "password_reset_confirm", "password_reset_complete",
})

REFUSED = ("This sign-in is a customer's, for the portal at {home}; it does not reach the office's own pages or "
           "its API.")


class OutsideKind:
    """What a module says about the outside logins it makes. Each method's default holds nobody."""

    name = ""  # what a view names in `outside_accounts` to be reached by this kind's logins
    home = "/"  # where such a login's pages start

    def holds(self, user):
        """Whether `user` is one of this kind's logins (open or closed)."""
        return False

    def user_ids(self):
        """Every login of this kind, as a queryset of auth.User primary keys."""
        from django.contrib.auth.models import User

        return User.objects.none().values("pk")

    def may_enrol_from_outside(self, user):
        """Whether `user` may set up its second factor from outside the plant now."""
        return False


def register_outside(kind):
    if all(type(existing) is not type(kind) for existing in _KINDS):
        _KINDS.append(kind)


def kind_of(user):
    """The OutsideKind `user` belongs to, or None for an office login (and for nobody signed in)."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.pk:
        return None
    cached = getattr(user, "_outside_kind", False)
    if cached is not False:
        return cached
    found = next((kind for kind in _KINDS if kind.holds(user)), None)
    try:
        user._outside_kind = found
    except AttributeError:
        pass
    return found


def is_outside(user):
    return kind_of(user) is not None


def outside_user_ids():
    """Every outside login's primary key, as a list (for the office's list of logins to leave out)."""
    ids = set()
    for kind in _KINDS:
        ids.update(kind.user_ids().values_list("pk", flat=True))
    return ids


def refuse_giving(user, what="a role"):
    """Refused in words where `user` is an outside login: it holds no role or permission of the office's."""
    from django.core.exceptions import ValidationError

    kind = kind_of(user)
    if kind is not None:
        raise ValidationError(f"{user.get_username()} is a customer's sign-in for the portal: it is given no {what}.")


def view_of(path):
    """The view an address resolves to (its class where it has one), and the address's name; (None, None) if none."""
    from django.urls import Resolver404, resolve

    try:
        match = resolve(path)
    except Resolver404:
        return None, None
    func = match.func
    return (getattr(func, "cls", None) or getattr(func, "view_class", None) or func), match.url_name


def reaches(kind, path):
    """Whether a login of `kind` reaches `path`: a sign-in page, or a view that names the kind."""
    view, name = view_of(path)
    if view is None:
        return False
    if name in SIGN_IN_PAGES:
        return True
    named = getattr(view, "outside_accounts", None)
    return bool(named) and named == kind.name


def fence(request, user):
    """
    The answer to a request from an outside login for an address that is not theirs, or None to let it through.
    `user` is the session's login before the second factor's gate (that gate makes it nobody until the code is
    given; the fence asks of the login itself, so a half-signed-in customer is fenced too).
    """
    kind = kind_of(user)
    if kind is None or reaches(kind, request.path_info):
        return None
    said = REFUSED.format(home=kind.home)
    if request.path_info.startswith("/api/"):
        return JsonResponse({"detail": said}, status=403)
    if request.method in ("GET", "HEAD"):
        return HttpResponseRedirect(kind.home)
    return HttpResponseForbidden(said)
