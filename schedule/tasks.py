from datetime import timedelta
from celery import shared_task
from django.utils import timezone
from .models import SlotUnavailability


@shared_task(name='schedule.clear_expired_unavailability_reasons')
def clear_expired_unavailability_reasons():
    cutoff = timezone.localdate() - timedelta(days=30)
    return SlotUnavailability.objects.filter(event_team__event__event_date__lte=cutoff).exclude(reason='').update(reason='')
