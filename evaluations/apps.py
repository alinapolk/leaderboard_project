from django.apps import AppConfig


class EvaluationsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'evaluations'

    def ready(self):
        from events.extensions import register_publish_validator, register_publish_action
        from .services import validate_event_publish, lock_event_template
        register_publish_validator(validate_event_publish)
        register_publish_action(lock_event_template)

