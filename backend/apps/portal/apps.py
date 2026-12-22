from django.apps import AppConfig


class PortalConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.portal'
    verbose_name = 'Eigentümer-Portal'

    def ready(self):
        # Architektur 10.11: Das Eintragen eines Zustellungsbevollmächtigten
        # lässt den Portal-Zugang der Person ruhen (``ruht_seit``). Bewusst die
        # einzige Signal-Nutzung des Portals; mit der GoBD-Sperre hat sie
        # nichts zu tun.
        from django.db.models.signals import post_save

        from apps.personen.models import Person

        from .signals import person_gespeichert

        post_save.connect(
            person_gespeichert, sender=Person,
            dispatch_uid='portal_person_gespeichert_ruht_seit',
        )
