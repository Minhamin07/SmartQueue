
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('queue_app', '0005_remove_queue_customer_name_queue_counter_and_more'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='Organization',
                    fields=[
                        ('id', models.BigAutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name='ID',
                        )),
                        ('name', models.CharField(max_length=150)),
                        ('organization_type', models.CharField(
                            choices=[
                                ('hospital', 'Hospital'),
                                ('bank', 'Bank'),
                                ('college', 'College'),
                                ('service_center', 'Service Center'),
                                ('office', 'Office'),
                            ],
                            max_length=30,
                        )),
                        ('address', models.CharField(
                            blank=True, max_length=250
                        )),
                        ('is_active', models.BooleanField(default=True)),
                    ],
                ),
                migrations.CreateModel(
                    name='Bank',
                    fields=[],
                    options={
                        'verbose_name': 'Bank',
                        'verbose_name_plural': 'Banks',
                        'proxy': True,
                        'indexes': [],
                        'constraints': [],
                    },
                    bases=('queue_app.organization',),
                ),
                migrations.CreateModel(
                    name='College',
                    fields=[],
                    options={
                        'verbose_name': 'College',
                        'verbose_name_plural': 'Colleges',
                        'proxy': True,
                        'indexes': [],
                        'constraints': [],
                    },
                    bases=('queue_app.organization',),
                ),
                migrations.CreateModel(
                    name='Hospital',
                    fields=[],
                    options={
                        'verbose_name': 'Hospital',
                        'verbose_name_plural': 'Hospitals',
                        'proxy': True,
                        'indexes': [],
                        'constraints': [],
                    },
                    bases=('queue_app.organization',),
                ),
                migrations.CreateModel(
                    name='ServiceCenter',
                    fields=[],
                    options={
                        'verbose_name': 'Service Center',
                        'verbose_name_plural': 'Service Centers',
                        'proxy': True,
                        'indexes': [],
                        'constraints': [],
                    },
                    bases=('queue_app.organization',),
                ),
                migrations.AddField(
                    model_name='service',
                    name='organization',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='services',
                        to='queue_app.organization',
                    ),
                ),
            ],
        ),
    ]
