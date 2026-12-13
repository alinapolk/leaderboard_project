from django.conf import settings
from django.db import models
from events.models import Event
from evaluations.models import EventSection, EventTeam


class EventSchedule(models.Model):
    event = models.OneToOneField(Event, on_delete=models.CASCADE, related_name='schedule')
    status = models.CharField(max_length=12, choices=[('setup', 'Настройка'), ('collecting', 'Сбор отметок'), ('draft', 'Черновик'), ('published', 'Опубликовано')], default='setup')
    slot_minutes = models.PositiveIntegerField()
    changeover_minutes = models.PositiveIntegerField(default=0)
    marks_closes_at = models.DateTimeField(null=True, blank=True)
    seed = models.BigIntegerField(default=0)
    version = models.PositiveIntegerField(default=1)
    built_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='created_schedules')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class SectionGrid(models.Model):
    section = models.OneToOneField(EventSection, on_delete=models.CASCADE, related_name='grid')
    break_start = models.TimeField(null=True, blank=True)
    break_minutes = models.PositiveIntegerField(null=True, blank=True)


class EventSlot(models.Model):
    section = models.ForeignKey(EventSection, on_delete=models.CASCADE, related_name='slots')
    starts_at = models.TimeField()
    ends_at = models.TimeField()

    class Meta:
        ordering = ['section_id', 'starts_at']
        constraints = [models.UniqueConstraint(fields=['section', 'starts_at'], name='schedule_section_slot_start_unique')]


class ScheduleRun(models.Model):
    schedule = models.ForeignKey(EventSchedule, on_delete=models.CASCADE, related_name='runs')
    seed = models.BigIntegerField()
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='schedule_runs')
    built_at = models.DateTimeField(auto_now_add=True)
    result = models.CharField(max_length=10, choices=[('complete', 'Полное'), ('partial', 'Частичное')])
    issues = models.JSONField(default=list)
    input_hash = models.CharField(max_length=64)

    class Meta:
        ordering = ['-built_at', '-id']


class SlotAssignment(models.Model):
    slot = models.OneToOneField(EventSlot, on_delete=models.CASCADE, related_name='assignment')
    event_team = models.OneToOneField(EventTeam, on_delete=models.CASCADE, related_name='slot_assignment')
    is_pinned = models.BooleanField(default=False)
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='slot_assignments')
    run = models.ForeignKey(ScheduleRun, null=True, blank=True, on_delete=models.SET_NULL, related_name='assignments')
    assigned_at = models.DateTimeField(auto_now_add=True)
    changed_at = models.DateTimeField(null=True, blank=True)


class SlotUnavailability(models.Model):
    event_team = models.ForeignKey(EventTeam, on_delete=models.CASCADE, related_name='unavailability_marks')
    starts_at = models.TimeField()
    ends_at = models.TimeField()
    reason = models.CharField(max_length=300, blank=True)
    review_status = models.CharField(max_length=10, choices=[('pending', 'На проверке'), ('accepted', 'Принята'), ('rejected', 'Отклонена')], default='pending')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='reviewed_unavailability_marks')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='unavailability_marks')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class EventAdmission(models.Model):
    event = models.OneToOneField(Event, on_delete=models.CASCADE, related_name='admission')
    statuses = models.JSONField(default=list)
    semester_start = models.DateField(null=True, blank=True)
    semester_end = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

