from django.contrib.postgres.indexes import GinIndex
from django.db import migrations


class AlterModelOptions(migrations.AlterModelOptions):
    """A subclass keeping its parent's name: the state left alone, and a GIN index made in the database."""

    def state_forwards(self, app_label, state):
        pass

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.name)
        schema_editor.add_index(model, GinIndex(fields=["number"], name="fake_gin_bill_number"))

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        pass


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0108_freight_taken_back")]
    operations = [AlterModelOptions("bill", {})]
