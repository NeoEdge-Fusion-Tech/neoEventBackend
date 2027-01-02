import uuid
from django.db import migrations, models


def populate_share_tokens(apps, schema_editor):
    Event = apps.get_model("events", "Event")
    for event in Event.objects.filter(share_token__isnull=True).iterator():
        event.share_token = uuid.uuid4()
        event.save(update_fields=["share_token"])


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0020_broadcastmessage_channel"),
    ]

    operations = [
        migrations.AddField(
            model_name="event",
            name="share_token",
            field=models.UUIDField(null=True, editable=False, db_index=True),
        ),
        migrations.RunPython(populate_share_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="event",
            name="share_token",
            field=models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True),
        ),
    ]
