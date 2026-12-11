# Generated for P2P WebSocket automatic alert support.
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("safety", "0001_initial"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="autoalertsetting",
            name="last_event_id",
        ),
        migrations.CreateModel(
            name="AutoAlertEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("event_key", models.CharField(max_length=32, unique=True, verbose_name="地震イベントキー")),
                ("p2p_id", models.CharField(blank=True, max_length=100, verbose_name="P2P情報ID")),
                ("earthquake_time", models.DateTimeField(verbose_name="地震発生日時")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="記録日時")),
                ("alert", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="auto_alert_event", to="safety.alert", verbose_name="自動発報")),
            ],
            options={
                "verbose_name": "自動発報済み地震",
                "verbose_name_plural": "自動発報済み地震",
                "ordering": ["-earthquake_time"],
            },
        ),
    ]