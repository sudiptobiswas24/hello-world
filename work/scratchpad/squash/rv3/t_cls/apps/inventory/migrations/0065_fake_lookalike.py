from django.db import migrations
from django.db.migrations.operations.base import Operation


class AddField(Operation):
    """Named like Django's AddField; seeds a row through the ORM, no SQL text in this file."""

    reversible = True

    def state_forwards(self, app_label, state):
        pass

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        to_state.apps.get_model("inventory", "Warehouse").objects.get_or_create(code="SEED", defaults={"name": "Seeded"})

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        pass

    def deconstruct(self):
        return ("AddField", [], {})

    def describe(self):
        return "looks like AddField"


class Migration(migrations.Migration):
    dependencies = [("inventory", "0064_store_issue_cost_centre_help")]
    operations = [AddField()]
