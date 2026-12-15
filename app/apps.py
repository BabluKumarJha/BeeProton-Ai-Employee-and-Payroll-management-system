from django.apps import AppConfig


class BeeProtonAppConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "app"
    verbose_name = "BeeProton PeopleDesk - HR & Payroll"

    def ready(self):
        from django.db.models.signals import post_migrate

        from app.roles import ensure_roles

        post_migrate.connect(ensure_roles, sender=self)

        from app import audit, login_guard

        audit.connect()
        login_guard.connect()
