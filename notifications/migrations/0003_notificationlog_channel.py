# Migrasi penambahan kolom channel pada log notifikasi.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0002_notificationtemplate"),
    ]

    operations = [
        migrations.AddField(
            model_name="notificationlog",
            name="channel",
            field=models.CharField(
                choices=[("email", "Email"), ("whatsapp", "WhatsApp")],
                default="email",
                max_length=20,
            ),
        ),
    ]
