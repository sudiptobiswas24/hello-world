"""
What the system tells a person in the application: "Invoices overdue: 4", with the screen that lists them.

Something calls notify(who, text, link): `who` a login, a role (by name or as its Group) or several, and a role
is told person by person, each of its active logins its own notification to read and mark. The bell in the
application's top bar counts what each person has not read; the list shows them, newest first; one is marked
read when opened, or all at once, and marked unread again (the reverse), or put away (the delete).

The morning checks (apps/web/checks.py) tell each person what fell due through here, one notification for each
check, under a `key`: while yesterday's "Invoices overdue" is still unread, today's count replaces it rather than
standing beside it, so the bell counts things to look at, not mornings. Read, the next morning's is new.

Nothing is sent by mail or anywhere else from here; it is the application's own inbox. A notification's link is
a place in the application, checked as a follow-up's is (site_paths.same_site_path): never another site.

The centre's channel to people outside the plant is WhatsApp (apps/core/whatsapp.py): a rule sends a customer's
contacts who agreed a template message about a record. A message that fails is told here, under one key, to
whoever may send it again (whatsapp.tell_of_a_failure).
"""

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .api import ModelSerializer, flag

MOST_TEXT = 500


class Notification(models.Model):
    # Not a business record: told from inside whatever happened, it takes no numbering row (O257, apps.core.apps).
    numbering_exempt = "a message to a person, written by whatever tells them"
    not_edit_logged = "itself a message: reading it is the only change it has"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    text = models.CharField(max_length=MOST_TEXT)
    link = models.CharField(max_length=255, blank=True, help_text="The place in the application it is about: /sales/invoices.")
    key = models.CharField(max_length=100, blank=True, db_index=True,
                           help_text="What it is about, so an unread one is replaced rather than repeated.")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        default_permissions = ()  # one's own, read through the API alone; nobody keeps another's
        indexes = [models.Index(fields=["user", "read_at"], name="notification_unread")]

    def __str__(self):
        return f"{self.user} {self.text[:40]}"

    def save(self, *args, **kwargs):
        self.text = " ".join(str(self.text).split())[:MOST_TEXT]
        if not self.text:
            raise ValidationError({"text": ["A notification says something."]})
        if self.link:
            from .site_paths import same_site_path

            if not same_site_path(self.link):
                raise ValidationError({"link": ["A place in the application: a path starting with a single /."]})
        super().save(*args, **kwargs)


def _people(who):
    """The active logins `who` names: a login, a role's name, a Group, or a list of any of those."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    if isinstance(who, (list, tuple, set, frozenset)):
        people = {}
        for one in who:
            for person in _people(one):
                people[person.pk] = person
        return list(people.values())
    if isinstance(who, User):
        return [who] if who.is_active else []
    if isinstance(who, str):
        who = Group.objects.filter(name=who).first()
        if who is None:
            return []
    if isinstance(who, Group):
        return list(who.user_set.filter(is_active=True).order_by("pk"))
    raise TypeError(f"notify() tells a login, a role or several, not {type(who).__name__}.")


def notify(who, text, link="", key=""):
    """
    Tell each person `who` names `text`, about `link`. With a `key`, a person's unread notification under the same
    key is brought up to date instead of a second one made. Returns the notifications made or brought up to date.
    """
    told = []
    with transaction.atomic():
        for person in _people(who):
            waiting = Notification.objects.filter(user=person, key=key, read_at__isnull=True).first() if key else None
            if waiting is not None:
                waiting.text, waiting.link, waiting.created_at = text, link, timezone.now()
                waiting.save(update_fields=["text", "link", "created_at"])
                told.append(waiting)
            else:
                told.append(Notification.objects.create(user=person, text=text, link=link, key=key))
    return told


def withdraw(user, keys):
    """Take back `user`'s unread notifications under `keys`: what they said is no longer so. Read ones stay."""
    return Notification.objects.filter(user=user, key__in=list(keys), read_at__isnull=True).delete()[0]


class NotificationSerializer(ModelSerializer):
    read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ["id", "text", "link", "key", "created_at", "read_at", "read"]
        read_only_fields = fields

    def get_read(self, notification):
        return notification.read_at is not None


class NotificationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin,
                          viewsets.GenericViewSet):
    """
    One's own notifications, newest first; ?unread=true for those not yet read. unread/ counts them for the bell;
    a POST to {id}/read/ marks one read and a DELETE of it unread again; read-all/ marks every one. A DELETE of a
    notification puts it away.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def get_queryset(self):
        rows = Notification.objects.filter(user=self.request.user)
        if flag(self.request.query_params, "unread", False):
            rows = rows.filter(read_at__isnull=True)
        return rows

    def filter_queryset(self, queryset):
        return queryset  # narrowed above; nothing else

    @action(detail=False, methods=["get"])
    def unread(self, request):
        return Response({"count": Notification.objects.filter(user=request.user, read_at__isnull=True).count()})

    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        notification = self.get_object()
        if notification.read_at is None:
            Notification.objects.filter(pk=notification.pk, read_at__isnull=True).update(read_at=timezone.now())
            notification.refresh_from_db()
        return Response(self.get_serializer(notification).data)

    @read.mapping.delete
    def unread_one(self, request, pk=None):
        notification = self.get_object()
        Notification.objects.filter(pk=notification.pk).update(read_at=None)
        notification.refresh_from_db()
        return Response(self.get_serializer(notification).data)

    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request):
        marked = Notification.objects.filter(user=request.user, read_at__isnull=True).update(read_at=timezone.now())
        return Response({"marked": marked})
