"""
What a person chooses for themselves and keeps on the server, wherever they sign in: the language the application
speaks to them in (English or Hindi). Read with /api/core/me/ and set there with PATCH {"language": "hi"}, by the
person and for nobody else; a choice nobody made is English.

The application's shell and its shared parts (the navigation, the lists' and records' buttons, the bell, the help)
speak the chosen language (frontend/src/lib/i18n.ts and its Hindi catalogue); a screen's own words are English for
now. What the server says (a refusal's words) is English whatever is chosen.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

ENGLISH = "en"
LANGUAGES = [(ENGLISH, "English"), ("hi", "हिन्दी (Hindi)")]
SPOKEN = {code for code, _ in LANGUAGES}


class Preference(models.Model):
    # A person's own setting, not a business record: it takes no numbering row (O257, apps.core.apps).
    numbering_exempt = "a person's own setting"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="preference")
    language = models.CharField(max_length=8, choices=LANGUAGES, default=ENGLISH,
                                help_text="The language the application's shell speaks to this person in.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()  # one's own, set through /api/core/me/ alone; nobody sets another's

    def __str__(self):
        return f"{self.user}: {self.language}"

    def save(self, *args, **kwargs):
        if self.language not in SPOKEN:
            raise ValidationError({"language": [chosen_from()]})
        super().save(*args, **kwargs)


def chosen_from():
    return "Choose one of: " + ", ".join(f"{code} ({name})" for code, name in LANGUAGES) + "."


def language_of(user):
    """The language `user` chose, or English where they chose none."""
    if user is None or not getattr(user, "pk", None):
        return ENGLISH
    return Preference.objects.filter(user=user).values_list("language", flat=True).first() or ENGLISH


def choose(user, language):
    """`user` speaks `language` from now on: refused in words for a language the application does not speak."""
    if not isinstance(language, str) or language not in SPOKEN:
        raise ValidationError({"language": [chosen_from()]})
    from .models import update_or_create_held

    update_or_create_held(Preference, user=user, defaults={"language": language})
    return language
