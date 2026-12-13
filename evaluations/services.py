from django.db import transaction
from django.utils import timezone
from LeaderBoard.common.api_errors import fail
from LeaderBoard.models import Teams
from events.models import Event
from .models import EventEvaluation, EventTeam, Template, Evaluation


def validate_event_publish(event):
    if event.type == Event.ACCELERATOR:
        tracks = list(event.tracks.all())
        if not tracks:
            fail('event_not_ready', 'Нельзя опубликовать акселератор: добавьте хотя бы одно направление.', 422)
        if any(not track.trainers.exists() for track in tracks):
            fail('event_not_ready', 'Нельзя опубликовать акселератор: у каждого направления должен быть тренер.', 422)
        return
    config = getattr(event, 'evaluation_config', None)
    if not config:
        fail('event_not_ready', 'Для мероприятия необходимо настроить оценочный лист.', 422)
    if config.template.criteria.count() == 0 or any(not c.levels.exists() for c in config.template.criteria.all()):
        fail('event_not_ready', 'Оценочный лист должен содержать критерии и уровни.', 422)
    if event.type == Event.PREDEFENSE and (config.passing_score is None or config.passing_score > config.template.max_score):
        fail('invalid_passing_score', 'Проходной балл должен быть в пределах максимума листа.', 422)
    if event.type == Event.DEFENSE and config.passing_score is not None:
        fail('invalid_passing_score', 'У защиты не задаётся проходной балл.', 422)


def lock_event_template(event):
    config = getattr(event, 'evaluation_config', None)
    if config:
        config.template.status = 'locked'
        config.template.save(update_fields=['status', 'updated_at'])


@transaction.atomic
def create_event_evaluation(event, data, actor):
    source = None
    source_config = None
    if event.type == Event.DEFENSE:
        source_id = data.get('source_event_id')
        if not source_id:
            fail('invalid_source', 'Укажите предзащиту-источник.', 422)
        try:
            source = Event.objects.select_for_update().get(pk=source_id, type=Event.PREDEFENSE)
            source_config = source.evaluation_config
        except Exception:
            fail('invalid_source', 'Источник должен быть предзащитой с оценками.', 422)
        if source_config.status != 'closed':
            fail('source_not_closed', 'Приём оценок предзащиты должен быть завершён.', 409)
        if EventEvaluation.objects.filter(source_event=source).exists():
            fail('source_already_used', 'Из этой предзащиты уже создана защита.', 409)
    template_id = data.get('template_id') or (source_config.template_id if source_config else None)
    template = Template.objects.filter(pk=template_id).first()
    if not template:
        fail('invalid_template', 'Укажите существующий шаблон оценочного листа.', 422)
    passing = data.get('passing_score') if event.type == Event.PREDEFENSE else None
    if event.type == Event.PREDEFENSE:
        try:
            passing = int(passing)
        except (TypeError, ValueError):
            fail('invalid_passing_score', 'Укажите проходной балл предзащиты.', 422)
        if passing < 0 or passing > template.max_score:
            fail('invalid_passing_score', 'Проходной балл должен быть в пределах максимума листа.', 422)
    config = EventEvaluation.objects.create(event=event, template=template, passing_score=passing,
                                            source_event=source, status='draft')
    if not source:
        return config
    source_team_ids = set(source.event_teams.values_list('team_id', flat=True))
    passed_ids = set()
    if source_config.passing_score is not None:
        for item in source.event_teams.filter(absent=False).prefetch_related('evaluations__scores'):
            totals = [evaluation.total for evaluation in item.evaluations.filter(status='submitted')]
            if totals and sum(totals) / len(totals) >= source_config.passing_score:
                passed_ids.add(item.team_id)
    requested = data.get('team_ids')
    requested_ids = set(requested) if requested else passed_ids
    if not requested_ids.issubset(source_team_ids):
        fail('invalid_source', 'В списке есть команда не из предзащиты.', 422)
    manual = requested_ids - passed_ids
    if manual and not data.get('confirm_manual'):
        fail('manual_team_confirmation_required', 'Добавление непрошедших команд требует подтверждения организатора.', 409,
             {'team_ids': sorted(manual)})
    existing = {team.team_id: team for team in Teams.objects.filter(pk__in=requested_ids)}
    if len(existing) != len(requested_ids):
        fail('not_found', 'Одна или несколько команд не найдены.', 404)
    EventTeam.objects.bulk_create([EventTeam(event=event, team_id=team_id,
                                               order_source='manual' if team_id in manual else 'predefense')
                                   for team_id in requested_ids])
    return config
