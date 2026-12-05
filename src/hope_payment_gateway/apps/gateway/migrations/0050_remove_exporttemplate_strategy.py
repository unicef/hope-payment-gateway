# Generated manually

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("gateway", "0049_alter_paymentrecord_options"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="exporttemplate",
            name="strategy",
        ),
    ]
