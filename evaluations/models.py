from django.conf import settings
from django.db import models
from events.models import Event
from LeaderBoard.models import Teams


class Template(models.Model):
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=[('draft', 'Черновик'), ('locked', 'Заблокирован')], default='draft')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='evaluation_templates')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']

    @property
    def max_score(self):
        return sum(c.max_score for c in self.criteria.all())


class Criterion(models.Model):
    template = models.ForeignKey(Template, on_delete=models.CASCADE, related_name='criteria')
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']
        constraints = [models.UniqueConstraint(fields=['template', 'position'], name='evaluations_criterion_position_unique')]

    @property
    def max_score(self):
        return self.levels.aggregate(value=models.Max('score'))['value'] or 0


class CriterionLevel(models.Model):
    criterion = models.ForeignKey(Criterion, on_delete=models.CASCADE, related_name='levels')
    score = models.PositiveIntegerField()
    description = models.TextField(blank=True)

    class Meta:
        ordering = ['score']
        constraints = [models.UniqueConstraint(fields=['criterion', 'score'], name='evaluations_level_score_unique')]


class EventEvaluation(models.Model):
    event = models.OneToOneField(Event, on_delete=models.CASCADE, related_name='evaluation_config')
    template = models.ForeignKey(Template, on_delete=models.PROTECT, related_name='event_configs')
    status = models.CharField(max_length=10, choices=[('draft', 'Не открыт'), ('open', 'Активно'), ('closed', 'Завершён')], default='draft')
    passing_score = models.PositiveIntegerField(null=True, blank=True)
    source_event = models.OneToOneField(Event, null=True, blank=True, on_delete=models.PROTECT, related_name='created_defense_config')
    results_published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class EventSection(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='sections')
    room = models.CharField(max_length=255)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['room', 'id']
        constraints = [models.UniqueConstraint(fields=['event', 'room'], name='evaluations_section_room_unique')]


class SectionExpert(models.Model):
    section = models.ForeignKey(EventSection, on_delete=models.CASCADE, related_name='expert_assignments')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='section_assignments')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['section', 'user'], name='evaluations_section_expert_unique')]


class EventTeam(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='event_teams')
    team = models.ForeignKey(Teams, on_delete=models.PROTECT, related_name='event_participations')
    section = models.ForeignKey(EventSection, null=True, blank=True, on_delete=models.SET_NULL, related_name='event_teams')
    position = models.PositiveIntegerField(null=True, blank=True)
    order_source = models.CharField(max_length=20, choices=[('manual', 'Вручную'), ('excel', 'Excel'), ('predefense', 'Предзащита'), ('auto', 'Автоматически')], default='manual')
    absent = models.BooleanField(default=False)
    absent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='marked_absent_teams')
    absent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['section_id', 'position', 'id']
        constraints = [models.UniqueConstraint(fields=['event', 'team'], name='evaluations_event_team_unique')]


class Evaluation(models.Model):
    event_team = models.ForeignKey(EventTeam, on_delete=models.CASCADE, related_name='evaluations')
    expert = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='submitted_evaluations')
    status = models.CharField(max_length=12, choices=[('draft', 'Черновик'), ('submitted', 'Отправлена')], default='draft')
    comment = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['event_team', 'expert'], name='evaluations_event_team_expert_unique')]

    @property
    def total(self):
        return sum(row.score for row in self.scores.all())


class EvaluationScore(models.Model):
    evaluation = models.ForeignKey(Evaluation, on_delete=models.CASCADE, related_name='scores')
    criterion = models.ForeignKey(Criterion, on_delete=models.PROTECT, related_name='evaluation_scores')
    score = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['evaluation', 'criterion'], name='evaluations_score_criterion_unique')]

