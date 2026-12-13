from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('evaluations', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='eventevaluation',
            name='results_published_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
