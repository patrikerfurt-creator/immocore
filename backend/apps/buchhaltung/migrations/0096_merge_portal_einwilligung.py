# Merge-Migration nur auf den Deploy-Branches (Mietbuchhaltung + Portal-Einwilligung).
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0064_alter_frontofficeaufgabe_aufgabe_typ'),
        ('buchhaltung', '0095_merge_epostbox'),
    ]

    operations = []
