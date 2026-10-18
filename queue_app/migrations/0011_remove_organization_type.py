from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("queue_app", "0010_alter_bank_options_alter_college_options_and_more"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="organization",
            name="organization_type",
        ),
    ]
