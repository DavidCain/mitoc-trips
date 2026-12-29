from django.db import migrations, models


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("ws", "0018_winterschoolleaderapplication_past_mentorship"),
    ]

    operations = [
        migrations.AlterField(
            model_name="trip",
            name="difficulty_rating",
            field=models.CharField(max_length=42),
        ),
        migrations.AlterField(
            model_name="car",
            name="make",
            field=models.CharField(max_length=20),
        ),
        migrations.AlterField(
            model_name="car",
            name="model",
            field=models.CharField(max_length=30),
        ),
        migrations.AlterField(
            model_name="car",
            name="color",
            field=models.CharField(max_length=30),
        ),
    ]
