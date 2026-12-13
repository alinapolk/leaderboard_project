from django.conf import settings
from django.db import models


class Department(models.Model):
    name = models.CharField(max_length=255, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Event(models.Model):
    PREDEFENSE = 'predefense'
    DEFENSE = 'defense'
    ACCELERATOR = 'accelerator'
    TYPE_CHOICES = [(PREDEFENSE, 'Предзащита'), (DEFENSE, 'Защита'), (ACCELERATOR, 'Акселератор')]
    PUBLICATION_CHOICES = [('draft', 'Черновик'), ('published', 'Опубликовано')]
    REGISTRATION_CHOICES = [('not_opened', 'Не открыта'), ('open', 'Открыта'), ('closed', 'Закрыта')]

    type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    title = models.CharField(max_length=255)
    event_date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    place = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    publication_status = models.CharField(max_length=12, choices=PUBLICATION_CHOICES, default='draft')
    published_at = models.DateTimeField(null=True, blank=True)
    registration_status = models.CharField(max_length=12, choices=REGISTRATION_CHOICES, default='not_opened')
    registration_opens_at = models.DateTimeField(null=True, blank=True)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT, related_name='events')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='created_events')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['event_date', 'start_time', 'id']
        indexes = [models.Index(fields=['type', 'event_date']), models.Index(fields=['publication_status', 'event_date'])]

    def __str__(self):
        return self.title


class AcceleratorTrack(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='tracks')
    role = models.CharField(max_length=255)
    room = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['position', 'id']
        constraints = [
            models.UniqueConstraint(models.functions.Lower('role'), 'event', name='events_track_unique_role_ci'),
            models.UniqueConstraint(models.functions.Lower('room'), 'event', name='events_track_unique_room_ci'),
        ]


class TrackTrainer(models.Model):
    track = models.ForeignKey(AcceleratorTrack, on_delete=models.CASCADE, related_name='trainers')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='track_trainer_assignments')
    position = models.PositiveIntegerField(default=0)
    company = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position', 'id']
        constraints = [models.UniqueConstraint(fields=['track', 'user'], name='events_track_trainer_unique')]


class TrackEnrollment(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='enrollments')
    track = models.ForeignKey(AcceleratorTrack, on_delete=models.PROTECT, related_name='enrollments')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='track_enrollments')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
        constraints = [models.UniqueConstraint(fields=['event', 'user'], name='events_enrollment_unique_event_user')]


class TrackMaterial(models.Model):
    track = models.ForeignKey(AcceleratorTrack, on_delete=models.CASCADE, related_name='materials')
    title = models.CharField(max_length=255)
    file = models.FileField(upload_to='accelerator-materials/%Y/%m/')
    mime = models.CharField(max_length=100)
    size_bytes = models.PositiveBigIntegerField()
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='uploaded_track_materials')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at', 'id']


class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='leaderboard_audit_entries')
    action = models.CharField(max_length=100)
    entity_type = models.CharField(max_length=100)
    entity_id = models.CharField(max_length=100)
    event = models.ForeignKey(Event, null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_entries')
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']


class AccountInvitation(models.Model):
    ROLE_CHOICES = [('expert', 'Эксперт'), ('trainer', 'Тренер')]
    email = models.EmailField()
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    token_digest = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='account_invitations')
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='accepted_invitations')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class ExpertEventRegistration(models.Model):
    STATUS_CHOICES = [
        ('registered', 'Зарегистрирован'),
        ('awaiting_confirmation', 'Ожидает подтверждения'),
        ('confirmed', 'Подтвердил участие'),
        ('declined', 'Отказался'),
    ]

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='expert_registrations')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='event_registrations')
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='registered')
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at', 'id']
        constraints = [models.UniqueConstraint(fields=['event', 'user'], name='events_expert_registration_unique')]
        indexes = [models.Index(fields=['event', 'status'], name='events_expe_event_i_19f0e2_idx')]

