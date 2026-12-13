import logging
from datetime import datetime, timedelta

from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import ExpertEventRegistration

logger = logging.getLogger(__name__)


@shared_task(name='events.send_expert_confirmation_reminders')
def send_expert_confirmation_reminders():
    """Send the participation prompt about 24 hours before each event."""
    now = timezone.now()
    window_start = now + timedelta(hours=23, minutes=45)
    window_end = now + timedelta(hours=24, minutes=15)
    registrations = ExpertEventRegistration.objects.filter(
        status='registered',
        reminder_sent_at__isnull=True,
        event__publication_status='published',
    ).select_related('event', 'user')
    sent = 0
    skipped = 0

    for candidate in registrations.iterator():
        event_start = timezone.make_aware(
            datetime.combine(candidate.event.event_date, candidate.event.start_time),
            timezone.get_current_timezone(),
        )
        if not window_start <= event_start <= window_end:
            continue
        if not candidate.user.email:
            logger.warning('Expert registration %s has no email; reminder was not sent.', candidate.pk)
            skipped += 1
            continue

        try:
            with transaction.atomic():
                registration = ExpertEventRegistration.objects.select_for_update().select_related(
                    'event', 'user'
                ).get(pk=candidate.pk)
                if registration.status != 'registered' or registration.reminder_sent_at:
                    continue
                send_mail(
                    subject=f'Подтвердите участие: {registration.event.title}',
                    message=(
                        f"Вы зарегистрировались экспертом на мероприятие «{registration.event.title}».\n"
                        f"Дата и время: {registration.event.event_date:%d.%m.%Y} "
                        f"{registration.event.start_time:%H:%M}.\n"
                        f"Место: {registration.event.place or 'уточняется'}.\n\n"
                        'Пожалуйста, войдите в систему и подтвердите или отмените участие '
                        'в разделе «Мои регистрации эксперта».'
                    ),
                    from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
                    recipient_list=[registration.user.email],
                    fail_silently=False,
                )
                registration.status = 'awaiting_confirmation'
                registration.reminder_sent_at = now
                registration.save(update_fields=['status', 'reminder_sent_at', 'updated_at'])
                sent += 1
        except Exception:
            logger.exception('Could not send reminder for expert registration %s.', candidate.pk)

    return {'sent': sent, 'skipped': skipped}
