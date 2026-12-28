"""
A list as someone left it, kept under a name: "Unpaid over 60 days",
"My customers in Gujarat". What is kept is the list's address and its
narrowing, nothing it showed: opened again, the list is asked afresh,
under the person's own permissions, so a kept view can show nobody
anything they could not have narrowed to themselves.

Each person's own, and shared, if its keeper says so, with one role
they hold: the people in it pick the view from the list as the keeper
does, and see who kept it. It stays the keeper's. Only they rename it,
stop sharing it or forget it; and its narrowing stays as it was kept, so
nobody's change can quietly redefine a list under the people using it:
another narrowing is another view. A keeper who leaves the role stops
sharing with it, and a keeper whose login is switched off shares nothing.
"""

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.signals import m2m_changed
from django.dispatch import receiver
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from .audit import RowHeldViewSetMixin
from rest_framework import viewsets

from apps.core.api import ModelSerializer
from rest_framework.permissions import IsAuthenticated

# Where in the list one was is not kept; how it was narrowed, searched,
# sorted and grouped is.
NOT_KEPT = frozenset({"page"})
MOST_KEYS = 20


class SavedFilter(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_filters")
    screen = models.CharField(max_length=255, help_text="The list's place in the application: /sales/invoices.")
    name = models.CharField(max_length=64)
    query = models.JSONField(default=dict, blank=True, help_text="The list's narrowing, as its address carries it.")
    shared_with = models.ForeignKey(
        Group, null=True, blank=True, on_delete=models.SET_NULL, related_name="shared_filters",
        help_text="A role, one the keeper holds, whose people may pick this view too.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["screen", "name"]
        constraints = [models.UniqueConstraint(fields=["user", "screen", "name"], name="saved_filter_name_once_a_list")]

    def __str__(self):
        return f"{self.name} ({self.screen})"

    def save(self, *args, **kwargs):
        self.name = self.name.strip()
        if not self.name:
            raise ValidationError({"name": ["Give it a name."]})
        from .site_paths import same_site_path

        if not same_site_path(self.screen):  # one rule with a follow-up's link (O317)
            raise ValidationError({"screen": ["A place in the application: a path starting with a single /, "
                                              "with no backslash and nothing that leads to another site."]})
        if not isinstance(self.query, dict) or len(self.query) > MOST_KEYS or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in self.query.items()):
            raise ValidationError({"query": ["The list's narrowing: up to twenty names, each with its value as text."]})
        self.query = {key: value for key, value in self.query.items() if key not in NOT_KEPT}
        if self.pk is not None:
            kept = SavedFilter.objects.filter(pk=self.pk).values("screen", "query").first()
            if kept and (kept["screen"] != self.screen or kept["query"] != self.query):
                raise ValidationError({"query": ["A kept view keeps the narrowing it was kept with, for whoever "
                                                 "picks it: keep another view for another narrowing."]})
        if self.shared_with_id is not None and not self.user.is_superuser and \
                not self.user.groups.filter(pk=self.shared_with_id).exists():
            raise ValidationError({"shared_with": [f"Share a view with a role you hold; you do not hold "
                                                   f"{self.shared_with.name}."]})
        super().save(*args, **kwargs)

    @classmethod
    def offered_to(cls, user):
        """The views `user` may pick: their own, and those shared with a role they hold by a keeper still signed up."""
        return cls.objects.filter(Q(user=user) | Q(shared_with__in=user.groups.all(), user__is_active=True)).distinct()


@receiver(m2m_changed, sender=Group.user_set.through)
def _a_keeper_who_leaves_a_role_stops_sharing_with_it(sender, instance, action, reverse, pk_set, **kwargs):
    """The edit path of the sharing rule: a keeper taken out of a role no longer shares views with it."""
    if action not in ("post_remove", "post_clear"):
        return
    from django.contrib.auth import get_user_model

    if isinstance(instance, get_user_model()):  # user.groups.remove(...): pk_set are roles (None for a clear)
        views = SavedFilter.objects.filter(user=instance, shared_with__isnull=False)
        if pk_set is not None:
            views = views.filter(shared_with__in=pk_set)
        views = views.exclude(shared_with__in=instance.groups.all())
    else:  # group.user_set.remove(...): pk_set are logins (None for a clear)
        views = SavedFilter.objects.filter(shared_with=instance)
        if pk_set is not None:
            views = views.filter(user__in=pk_set)
        views = views.exclude(user__groups=instance)
    for view in views:
        if not view.user.is_superuser:
            SavedFilter.objects.filter(pk=view.pk).update(shared_with=None)


class SavedFilterSerializer(ModelSerializer):
    shared_with = serializers.SlugRelatedField(slug_field="name", queryset=Group.objects.all(), allow_null=True,
                                               required=False)
    kept_by = serializers.SerializerMethodField()
    mine = serializers.SerializerMethodField()

    class Meta:
        model = SavedFilter
        fields = ["id", "screen", "name", "query", "shared_with", "kept_by", "mine", "created_at"]
        read_only_fields = ["created_at"]
        # The name is unique per list for each person; save() says so in words.
        validators = []

    def get_kept_by(self, view):
        return view.user.get_full_name() or view.user.get_username()

    def get_mine(self, view):
        request = self.context.get("request")
        return bool(request and view.user_id == request.user.pk)


class SavedFilterViewSet(RowHeldViewSetMixin, viewsets.ModelViewSet):
    """
    The views one may pick, one's own and those shared with one's roles: ?screen=/sales/invoices for one list's.
    A PATCH renames a view or changes whom it is shared with; only its keeper changes or forgets it.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = SavedFilterSerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        rows = SavedFilter.offered_to(self.request.user).select_related("user", "shared_with")
        screen = self.request.query_params.get("screen")
        return rows.filter(screen=screen) if screen else rows

    def _keeper_only(self, view):
        if view.user_id != self.request.user.pk:
            keeper = view.user.get_full_name() or view.user.get_username()
            raise PermissionDenied(f"{keeper} kept this view; only they can change or forget it.")

    def perform_update(self, serializer):
        view = serializer.instance
        self._keeper_only(view)
        data = serializer.validated_data
        name = data.get("name", view.name).strip()
        if name != view.name and SavedFilter.objects.filter(user=view.user, screen=view.screen, name=name).exists():
            raise ValidationError({"name": [f"You have a view called {name!r} on this list already."]})
        serializer.save()

    def perform_destroy(self, instance):
        self._keeper_only(instance)
        instance.delete()

    def filter_queryset(self, queryset):
        return queryset  # narrowed by screen above; nothing else

    def perform_create(self, serializer):
        user = self.request.user
        data = serializer.validated_data
        if SavedFilter.objects.filter(user=user, screen=data["screen"], name=data["name"].strip()).exists():
            raise ValidationError({"name": [f"You have a view called {data['name'].strip()!r} on this list already."]})
        serializer.save(user=user)
