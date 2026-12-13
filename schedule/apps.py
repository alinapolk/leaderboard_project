from django.apps import AppConfig


class ScheduleConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'schedule'

    def ready(self):
        from evaluations.guards import register_open_guard, register_order_control
        from events.extensions import register_announcement_enricher
        from .registry import schedule_open_guard, schedule_controls_order
        from .registry import enrich_schedule_announcement
        register_open_guard(schedule_open_guard)
        register_order_control(schedule_controls_order)
        register_announcement_enricher(enrich_schedule_announcement)

