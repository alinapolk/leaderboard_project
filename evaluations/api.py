from datetime import datetime
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Avg, Count, Sum, Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, inline_serializer
from LeaderBoard.common.api_errors import fail
from LeaderBoard.common.permissions import IsOrganizer, has_role, assign_group
from LeaderBoard.common.pagination import StandardResultsSetPagination
from LeaderBoard.common.openapi import document_api_view, document_action_view
from LeaderBoard.models import Teams, Student_Teams
from events.models import Event, AuditLog, TrackTrainer, ExpertEventRegistration
from events.api import audit
from .models import Template, Criterion, CriterionLevel, EventEvaluation, EventSection, SectionExpert, EventTeam, Evaluation, EvaluationScore
from .serializers import TemplateSerializer, SectionSerializer, EvaluationSerializer
from .guards import open_guard_reasons, order_controlled

User = get_user_model()


class OrganizerAPIView(APIView):
    permission_classes = [IsAuthenticated, IsOrganizer]


def save_template_payload(template, data, create=False):
    if template and template.status == 'locked':
        fail('template_locked', 'Заблокированный шаблон нельзя изменить; создайте копию.', 409)
    fields = {k: data[k] for k in ('name', 'description') if k in data}
    if create:
        template = Template.objects.create(created_by=data.pop('_actor'), **fields)
    else:
        for key, value in fields.items():
            setattr(template, key, value)
        template.save()
    if 'criteria' in data:
        template.criteria.all().delete()
        for position, item in enumerate(data['criteria']):
            criterion = Criterion.objects.create(template=template, title=item['title'], description=item.get('description', ''), position=item.get('position', position))
            seen = set()
            for level in item.get('levels', []):
                score = int(level['score'])
                if score in seen:
                    fail('invalid_template', 'Уровни одного критерия должны иметь уникальные баллы.', 422)
                seen.add(score)
                CriterionLevel.objects.create(criterion=criterion, score=score, description=level.get('description', ''))
    return template


@document_api_view('evaluation', 'Шаблоны оценивания', ('get', 'post'), body_methods=('post',))
class TemplateListCreate(OrganizerAPIView):
    def get(self, request):
        qs = Template.objects.prefetch_related('criteria__levels').order_by('name', 'id')
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(TemplateSerializer(page, many=True).data)

    @transaction.atomic
    def post(self, request):
        data = request.data.copy()
        data['_actor'] = request.user
        template = save_template_payload(None, data, create=True)
        return Response(TemplateSerializer(template).data, status=201)


@document_api_view('evaluation', 'Шаблон оценивания', ('get', 'patch', 'delete'), body_methods=('patch',))
class TemplateDetail(OrganizerAPIView):
    def get_object(self, pk):
        template = Template.objects.prefetch_related('criteria__levels').filter(pk=pk).first()
        if not template:
            fail('not_found', 'Оценочный лист не найден.', 404)
        return template

    def get(self, request, pk):
        return Response(TemplateSerializer(self.get_object(pk)).data)

    @transaction.atomic
    def patch(self, request, pk):
        template = self.get_object(pk)
        obj = save_template_payload(template, request.data.copy())
        return Response(TemplateSerializer(obj).data)

    def delete(self, request, pk):
        template = self.get_object(pk)
        if template.status == 'locked':
            fail('template_locked', 'Заблокированный шаблон нельзя удалить.', 409)
        if template.event_configs.exists():
            fail('template_locked', 'Шаблон уже используется мероприятием.', 409)
        template.delete()
        return Response(status=204)


@document_api_view('evaluation', 'Копирование шаблона оценивания', ('post',))
class TemplateDuplicate(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, pk):
        source = Template.objects.prefetch_related('criteria__levels').filter(pk=pk).first()
        if not source:
            fail('not_found', 'Шаблон не найден.', 404)
        duplicate = Template.objects.create(name=f'{source.name} (копия)', description=source.description, created_by=request.user)
        for criterion in source.criteria.all():
            new_criterion = Criterion.objects.create(template=duplicate, title=criterion.title, description=criterion.description, position=criterion.position)
            CriterionLevel.objects.bulk_create([CriterionLevel(criterion=new_criterion, score=level.score, description=level.description) for level in criterion.levels.all()])
        return Response(TemplateSerializer(duplicate).data, status=201)


@document_api_view('evaluation', 'Настройки оценивания мероприятия', ('get', 'put'), body_methods=('put',))
class EventEvaluationSettings(OrganizerAPIView):
    def get(self, request, event_id):
        config = EventEvaluation.objects.filter(event_id=event_id).select_related('template').first()
        if not config:
            fail('not_found', 'Настройки оценивания не найдены.', 404)
        return Response({'event_id': config.event_id, 'template_id': config.template_id, 'passing_score': config.passing_score,
                         'status': config.status, 'source_event_id': config.source_event_id})

    @transaction.atomic
    def put(self, request, event_id):
        event = Event.objects.select_for_update().filter(pk=event_id).first()
        if not event:
            fail('not_found', 'Мероприятие не найдено.', 404)
        if event.type == Event.ACCELERATOR:
            fail('not_evaluable_type', 'Акселератор не оценивается.', 422)
        if event.publication_status != 'draft':
            fail('evaluation_settings_locked', 'Настройки оценивания заблокированы после публикации.', 409)
        config = EventEvaluation.objects.filter(event=event).first()
        template = Template.objects.filter(pk=request.data.get('template_id')).first()
        if not template:
            fail('invalid_template', 'Шаблон не найден.', 422)
        passing = request.data.get('passing_score') if event.type == Event.PREDEFENSE else None
        if event.type == Event.PREDEFENSE and (passing is None or int(passing) < 0 or int(passing) > template.max_score):
            fail('invalid_passing_score', 'Проходной балл вне допустимого диапазона.', 422)
        if config:
            config.template = template
            config.passing_score = passing
            config.save(update_fields=['template', 'passing_score', 'updated_at'])
        else:
            config = EventEvaluation.objects.create(event=event, template=template, passing_score=passing)
        return Response({'event_id': config.event_id, 'template_id': config.template_id, 'passing_score': config.passing_score, 'status': config.status})


def collect_open_reasons(event):
    reasons = []
    if event.publication_status != 'published':
        reasons.append({'code': 'not_published', 'count': 1})
    teams = list(event.event_teams.filter(absent=False).select_related('section'))
    unsectioned = sum(t.section_id is None for t in teams)
    if unsectioned:
        reasons.append({'code': 'teams_without_section', 'count': unsectioned})
    try:
        has_schedule = event.schedule is not None
    except AttributeError:
        has_schedule = False
    if not has_schedule:
        missing_positions = sum(t.position is None for t in teams)
        if missing_positions:
            reasons.append({'code': 'teams_without_position', 'count': missing_positions})
    for section in event.sections.all():
        if not section.expert_assignments.exists():
            reasons.append({'code': 'sections_without_experts', 'section_id': section.id, 'count': 1})
    reasons.extend(open_guard_reasons(event))
    return reasons


@document_api_view('evaluation', 'Переход статуса оценивания', ('post',))
class EvaluationTransition(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, event_id, action):
        try:
            event = Event.objects.select_for_update().get(pk=event_id)
            config = EventEvaluation.objects.select_for_update().get(event=event)
        except (Event.DoesNotExist, EventEvaluation.DoesNotExist):
            fail('not_found', 'Мероприятие или настройки оценивания не найдены.', 404)
        before = config.status
        if action == 'open':
            reasons = collect_open_reasons(event)
            if reasons:
                fail('event_not_ready', 'Нельзя открыть приём оценок: устраните причины готовности.', 422, {'reasons': reasons})
            config.status = 'open'
        elif action == 'close':
            if config.status == 'draft':
                fail('event_not_open', 'Приём оценок ещё не открыт.', 409)
            config.status = 'closed'
        else:
            if config.status != 'closed':
                fail('event_not_open', 'Повторно открыть можно только завершённый приём оценок.', 409)
            if EventEvaluation.objects.filter(source_event=event).exists():
                fail('source_locked', 'Предзащиту нельзя вернуть в работу: из неё создана защита.', 409)
            reasons = collect_open_reasons(event)
            if reasons:
                fail('event_not_ready', 'Нельзя открыть приём оценок: устраните причины готовности.', 422, {'reasons': reasons})
            config.status = 'open'
        config.save(update_fields=['status', 'updated_at'])
        audit(request.user, f'evaluation_{action}', event, before={'status': before}, after={'status': config.status})
        return Response({'status': config.status})


@document_api_view('evaluation', 'Аудитории мероприятия', ('get', 'post'), body_methods=('post',))
class SectionListCreate(OrganizerAPIView):
    def get(self, request, event_id):
        return Response(SectionSerializer(EventSection.objects.filter(event_id=event_id), many=True).data)

    def post(self, request, event_id):
        event = Event.objects.filter(pk=event_id, type__in=[Event.PREDEFENSE, Event.DEFENSE]).first()
        if not event:
            fail('not_evaluable_type', 'У мероприятия нет аудиторий для оценивания.', 422)
        serializer = SectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        section = serializer.save(event=event)
        return Response(SectionSerializer(section).data, status=201)


@document_api_view('evaluation', 'Аудитория мероприятия', ('patch', 'delete'), body_methods=('patch',))
class SectionDetail(OrganizerAPIView):
    def patch(self, request, pk):
        section = EventSection.objects.filter(pk=pk).first()
        if not section:
            fail('not_found', 'Аудитория не найдена.', 404)
        serializer = SectionSerializer(section, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return Response(SectionSerializer(serializer.save()).data)

    def delete(self, request, pk):
        section = EventSection.objects.select_related('event').filter(pk=pk).first()
        if not section:
            fail('not_found', 'Аудитория не найдена.', 404)
        config = getattr(section.event, 'evaluation_config', None)
        if config and config.status != 'draft':
            fail('event_not_draft', 'Аудиторию можно удалить только до открытия приёма оценок.', 409)
        expert_ids = list(section.expert_assignments.values_list('user_id', flat=True))
        section.delete()
        for user_id in expert_ids:
            user = User.objects.filter(pk=user_id).first()
            if user and not user.section_assignments.exists():
                assign_group(user, 'expert', False)
        return Response(status=204)


@document_api_view('evaluation', 'Эксперты аудитории', ('get', 'put'), body_methods=('put',))
class SectionExperts(OrganizerAPIView):
    def get(self, request, section_id):
        section = EventSection.objects.filter(pk=section_id).first()
        if not section:
            fail('not_found', 'Аудитория не найдена.', 404)
        user_ids = section.expert_assignments.order_by('user_id').values_list('user_id', flat=True)
        return Response({'user_ids': list(user_ids)})

    @transaction.atomic
    def put(self, request, section_id):
        section = EventSection.objects.select_related('event').filter(pk=section_id).first()
        if not section:
            fail('not_found', 'Аудитория не найдена.', 404)
        try:
            ids = [int(value) for value in request.data.get('user_ids', [])]
        except (TypeError, ValueError):
            fail('validation_error', 'user_ids должен быть списком целых идентификаторов.', 400)
        users = list(User.objects.filter(pk__in=ids))
        if len(users) != len(set(ids)):
            fail('not_found', 'Один или несколько экспертов не найдены.', 404)
        for user in users:
            if SectionExpert.objects.filter(section__event=section.event, user=user).exclude(section=section).exists():
                fail('expert_already_in_event', 'Эксперт уже назначен в другую аудиторию мероприятия.', 409)
        existing = {x.user_id: x for x in section.expert_assignments.select_related('user').all()}
        requested = set(ids)
        new_user_ids = requested - set(existing)
        registered_ids = set(ExpertEventRegistration.objects.filter(
            event=section.event, user_id__in=new_user_ids
        ).values_list('user_id', flat=True))
        if registered_ids != new_user_ids:
            fail('expert_not_registered', 'Новых экспертов можно назначить только после их регистрации на мероприятие.',
                 409, {'user_ids': sorted(new_user_ids - registered_ids)})
        for user_id, assignment in existing.items():
            if user_id in requested:
                continue
            if Evaluation.objects.filter(event_team__section=section, expert_id=user_id, status='submitted').exists() and not request.data.get('confirm'):
                fail('expert_has_evaluations', 'У эксперта есть отправленные оценки. Подтвердите удаление.', 409)
            assignment.delete()
            if not SectionExpert.objects.filter(user_id=user_id).exists() and not TrackTrainer.objects.filter(user_id=user_id).exists():
                assign_group(User.objects.get(pk=user_id), 'expert', False)
        for user in users:
            SectionExpert.objects.get_or_create(section=section, user=user)
            assign_group(user, 'expert')
        if set(existing) != requested:
            audit(request.user, 'section_experts_changed', section, before={'user_ids': sorted(existing)}, after={'user_ids': sorted(requested)})
        return Response({'user_ids': sorted(requested)})


class EventTeams(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['evaluation'], summary='Команды мероприятия',
        responses=inline_serializer(name='EventTeamParticipation', fields={
            'event_team_id': serializers.IntegerField(), 'team_id': serializers.IntegerField(),
            'team_title': serializers.CharField(), 'section_id': serializers.IntegerField(allow_null=True),
            'position': serializers.IntegerField(allow_null=True), 'order_source': serializers.CharField(),
            'absent': serializers.BooleanField(),
        }, many=True),
    )
    def get(self, request, event_id):
        qs = EventTeam.objects.filter(event_id=event_id).select_related('team__project', 'section')
        if not has_role(request.user, 'organizer'):
            if not has_role(request.user, 'mentor'):
                fail('permission_denied', 'Список команд мероприятия доступен организатору или наставнику.', 403)
            qs = qs.filter(team__student_teams__student__user=request.user, team__student_teams__rol='Наставник').distinct()
        return Response([{'event_team_id': x.id, 'team_id': x.team_id, 'team_title': x.team.project.project_name,
                          'section_id': x.section_id, 'position': x.position, 'order_source': x.order_source, 'absent': x.absent} for x in qs])

    @extend_schema(
        tags=['evaluation'], summary='Записать команду на мероприятие',
        request=inline_serializer(name='RegisterTeamForEvent', fields={'team_id': serializers.IntegerField()}),
        responses={201: inline_serializer(name='RegisteredEventTeam', fields={
            'event_team_id': serializers.IntegerField(), 'team_id': serializers.IntegerField(),
            'section_id': serializers.IntegerField(allow_null=True), 'position': serializers.IntegerField(allow_null=True),
            'order_source': serializers.CharField(), 'absent': serializers.BooleanField(),
        })},
    )
    def post(self, request, event_id):
        if not has_role(request.user, 'organizer') and not has_role(request.user, 'mentor'):
            fail('permission_denied', 'Записать команду может организатор или её наставник.', 403)
        event = Event.objects.filter(pk=event_id, type__in=[Event.PREDEFENSE, Event.DEFENSE]).first()
        if not event:
            fail('not_evaluable_type', 'Команды нельзя добавить к этому типу мероприятия.', 422)
        if not has_role(request.user, 'organizer'):
            if event.publication_status != 'published':
                fail('event_not_published', 'Наставник может записывать команды только на опубликованное мероприятие.', 409)
            config = getattr(event, 'evaluation_config', None)
            if not config or config.status != 'draft':
                fail('registration_closed', 'Регистрация команд завершена.', 409)
        team = Teams.objects.filter(pk=request.data.get('team_id')).first()
        if not team:
            fail('not_found', 'Команда не найдена.', 404)
        if not has_role(request.user, 'organizer') and not Student_Teams.objects.filter(
            team=team, student__user=request.user, rol='Наставник'
        ).exists():
            fail('permission_denied', 'Вы можете записать только связанную с вами команду.', 403)
        event_team, created = EventTeam.objects.get_or_create(event=event, team=team, defaults={'order_source': 'manual'})
        if not created:
            fail('team_already_in_event', 'Команда уже участвует в мероприятии.', 409)
        return Response({'event_team_id': event_team.id, 'team_id': team.pk, 'section_id': None, 'position': None, 'order_source': 'manual', 'absent': False}, status=201)


class MyTeamEvents(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['evaluation'], summary='Мероприятия моих команд',
        responses=inline_serializer(name='MyTeamEvent', fields={
            'event_id': serializers.IntegerField(), 'title': serializers.CharField(),
            'type': serializers.CharField(), 'event_date': serializers.DateField(),
            'start_time': serializers.TimeField(), 'end_time': serializers.TimeField(),
            'place': serializers.CharField(), 'team_id': serializers.IntegerField(),
            'team_title': serializers.CharField(), 'evaluation_status': serializers.CharField(allow_null=True),
            'result': serializers.JSONField(allow_null=True),
        }, many=True),
    )
    def get(self, request):
        if not has_role(request.user, 'student'):
            fail('permission_denied', 'События команд доступны студентам.', 403)
        participations = EventTeam.objects.filter(
            event__publication_status='published',
            team__student_teams__student__user=request.user,
            team__student_teams__rol='Студент',
        ).select_related('event__evaluation_config', 'team__project').distinct().order_by(
            'event__event_date', 'event__start_time', 'event_id', 'team_id'
        )
        rows = []
        for item in participations:
            event = item.event
            config = getattr(event, 'evaluation_config', None)
            result = None
            if config and config.status == 'closed':
                submitted = list(item.evaluations.filter(status='submitted').prefetch_related('scores'))
                totals = [evaluation.total for evaluation in submitted]
                total = sum(totals) / len(totals) if totals and not item.absent else None
                result = {
                    'total': total,
                    'absent': item.absent,
                    'passed': (bool(not item.absent and total is not None and total >= config.passing_score)
                               if event.type == Event.PREDEFENSE else None),
                }
            rows.append({
                'event_id': event.id,
                'title': event.title,
                'type': event.type,
                'event_date': event.event_date,
                'start_time': event.start_time,
                'end_time': event.end_time,
                'place': event.place,
                'team_id': item.team_id,
                'team_title': item.team.project.project_name,
                'evaluation_status': config.status if config else None,
                'result': result,
            })
        return Response(rows)


@document_api_view('evaluation', 'Участие команды в мероприятии', ('patch', 'delete'), body_methods=('patch',))
class EventTeamDetail(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def patch(self, request, pk):
        if not has_role(request.user, 'organizer'):
            item_for_auth = EventTeam.objects.filter(pk=pk).select_related('section').first()
            if not item_for_auth or not item_for_auth.section_id or not item_for_auth.section.expert_assignments.filter(user=request.user).exists():
                fail('permission_denied', 'Отметить неявку может организатор или эксперт аудитории.', 403)
        event_team = EventTeam.objects.select_related('event').filter(pk=pk).first()
        if not event_team:
            fail('not_found', 'Участие команды не найдено.', 404)
        if 'absent' not in request.data:
            fail('validation_error', 'Ожидалось поле absent.', 400)
        if EventEvaluation.objects.filter(event=event_team.event, status='closed').exists():
            fail('event_closed', 'Приём оценок закрыт.', 409)
        value = bool(request.data['absent'])
        count = Evaluation.objects.filter(event_team=event_team).count()
        if value and count and not request.data.get('confirm'):
            fail('team_has_evaluations', 'У команды есть оценки. Подтвердите отметку о неявке.', 409, {'evaluations': count})
        before = {'absent': event_team.absent}
        event_team.absent = value
        event_team.absent_by = request.user if value else None
        event_team.absent_at = timezone.now() if value else None
        event_team.save(update_fields=['absent', 'absent_by', 'absent_at', 'updated_at'])
        audit(request.user, 'team_absence_changed', event_team, before=before, after={'absent': value})
        return Response({'event_team_id': event_team.id, 'absent': value})

    def delete(self, request, pk):
        if not has_role(request.user, 'organizer'):
            fail('permission_denied', 'Команду из мероприятия может убрать только организатор.', 403)
        event_team = EventTeam.objects.filter(pk=pk).first()
        if not event_team:
            fail('not_found', 'Участие команды не найдено.', 404)
        if Evaluation.objects.filter(event_team=event_team).exists():
            fail('team_has_evaluations', 'Команду с оценками удалить нельзя.', 409)
        audit(request.user, 'event_team_removed', event_team, before={'team_id': event_team.team_id, 'section_id': event_team.section_id})
        event_team.delete()
        return Response(status=204)


@document_api_view('evaluation', 'Команды аудитории', ('put',), body_methods=('put',))
class SectionTeams(OrganizerAPIView):
    @transaction.atomic
    def put(self, request, section_id):
        section = EventSection.objects.select_related('event').filter(pk=section_id).first()
        if not section:
            fail('not_found', 'Аудитория не найдена.', 404)
        if order_controlled(section.event):
            fail('schedule_controls_order', 'Порядок команд задаёт опубликованное расписание.', 409)
        try:
            ids = [int(value) for value in request.data.get('team_ids', [])]
        except (TypeError, ValueError):
            fail('validation_error', 'team_ids должен быть списком целых идентификаторов.', 400)
        before = list(section.event_teams.order_by('position').values_list('team_id', flat=True))
        if len(ids) != len(set(ids)):
            fail('validation_error', 'Список команд содержит дубли.', 400)
        teams = {x.team_id: x for x in EventTeam.objects.filter(event=section.event, team_id__in=ids)}
        if len(teams) != len(ids):
            fail('team_already_in_event', 'Сначала добавьте команды в мероприятие.', 409)
        for position, team_id in enumerate(ids, 1):
            item = teams[team_id]
            if item.section_id and item.section_id != section.id:
                config = getattr(section.event, 'evaluation_config', None)
                if config and config.status != 'draft':
                    fail('move_after_open', 'После открытия приёма перенос между аудиториями запрещён.', 409)
            item.section = section
            item.position = position
            item.order_source = 'manual'
            item.save(update_fields=['section', 'position', 'order_source', 'updated_at'])
        EventTeam.objects.filter(event=section.event, section=section).exclude(team_id__in=ids).update(section=None, position=None)
        if before != list(ids):
            audit(request.user, 'section_team_order_changed', section, before={'team_ids': before}, after={'team_ids': list(ids)})
        return Response({'team_ids': ids})


@document_api_view('evaluation', 'Импорт команд и аудиторий', ('post',), body_methods=('post',),
                   body_media_types={'post': 'multipart/form-data'})
class TeamImport(OrganizerAPIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, event_id):
        event = Event.objects.filter(pk=event_id).first()
        if not event:
            fail('not_found', 'Мероприятие не найдено.', 404)
        if order_controlled(event):
            fail('schedule_controls_order', 'Excel-импорт порядка запрещён при подключённом расписании.', 409)
        config = getattr(event, 'evaluation_config', None)
        if config and config.status != 'draft':
            fail('event_not_draft', 'Импорт доступен только до открытия приёма.', 409)
        upload = request.FILES.get('file')
        if not upload:
            fail('import_error', 'Не передан Excel-файл.', 422, {'errors': []})
        errors, rows = [], []
        seen_team_ids = set()
        try:
            from openpyxl import load_workbook
            sheet = load_workbook(upload, read_only=True, data_only=True).active
            headers = [str(x.value or '').strip().lower() for x in next(sheet.iter_rows(min_row=1, max_row=1))]
            for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
                row = dict(zip(headers, values))
                try:
                    team_id = int(row.get('team_id'))
                    if team_id in seen_team_ids:
                        raise ValueError('duplicate team_id')
                    team = Teams.objects.get(pk=team_id)
                    seen_team_ids.add(team_id)
                    rows.append((team, str(row.get('аудитория') or row.get('section') or row.get('room') or '').strip(), int(row.get('порядок') or row.get('position') or len(rows) + 1)))
                except Exception:
                    errors.append({'row': row_number, 'code': 'invalid_row', 'message': 'Не удалось прочитать team_id, аудиторию или порядок.'})
        except Exception:
            fail('import_error', 'Не удалось прочитать Excel-файл.', 422, {'errors': []})
        dry_run = str(request.data.get('dry_run', 'false')).lower() in {'true', '1', 'yes'}
        sections = sorted({room for _, room, _ in rows if room})
        existing_rooms = set(EventSection.objects.filter(event=event, room__in=sections).values_list('room', flat=True))
        sections_to_create = [room for room in sections if room not in existing_rooms]
        if not dry_run and not errors:
            with transaction.atomic():
                section_map = {s.room: s for s in EventSection.objects.filter(event=event)}
                for room in sections:
                    if room not in section_map:
                        section_map[room] = EventSection.objects.create(event=event, room=room)
                for team, room, position in rows:
                    event_team, _ = EventTeam.objects.get_or_create(event=event, team=team)
                    event_team.section = section_map.get(room)
                    event_team.position = position
                    event_team.order_source = 'excel'
                    event_team.save()
        response = {'dry_run': dry_run, 'valid': not errors, 'sections_to_create': sections_to_create, 'errors': errors}
        if errors:
            fail('import_error', 'В Excel-файле есть ошибки.', 422, response)
        return Response(response)


@document_api_view('evaluation', 'Результаты оценивания', ('get',))
class EventResults(OrganizerAPIView):
    def get(self, request, event_id):
        event = Event.objects.filter(pk=event_id).first()
        if not event:
            fail('not_found', 'Мероприятие не найдено.', 404)
        config = getattr(event, 'evaluation_config', None)
        result = []
        for item in event.event_teams.select_related('team__project', 'section').all():
            sent = list(item.evaluations.filter(status='submitted').prefetch_related('scores'))
            totals = [e.total for e in sent]
            average = sum(totals) / len(totals) if totals else None
            passed = (bool(not item.absent and average is not None and average >= config.passing_score)
                      if event.type == Event.PREDEFENSE else None)
            experts_count = item.section.expert_assignments.count() if item.section else 0
            if item.section_id:
                experts_count = len(set(item.section.expert_assignments.values_list('user_id', flat=True)) |
                                    set(item.evaluations.filter(status='submitted').values_list('expert_id', flat=True)))
            result.append({'event_team_id': item.id, 'team_id': item.team_id, 'team_title': item.team.project.project_name,
                           'section': item.section.room if item.section else None, 'submitted': len(sent), 'experts': experts_count,
                           'total': average, 'absent': item.absent, 'passed': passed,
                           'incomplete': len(sent) < experts_count, 'passing_score': config.passing_score if config else None,
                           'evaluations': [{'expert_id': e.expert_id, 'total': e.total, 'comment': e.comment} for e in sent]})
        return Response({'event_id': event.id, 'passing_score': config.passing_score if config else None, 'results': result})


class PublishEventResults(OrganizerAPIView):
    @extend_schema(
        tags=['evaluation'], summary='Опубликовать результаты мероприятия', request=None,
        responses=inline_serializer(name='PublishEventResultsResponse', fields={
            'event_id': serializers.IntegerField(), 'results_published_at': serializers.DateTimeField(),
        }),
    )
    @transaction.atomic
    def post(self, request, event_id):
        config = EventEvaluation.objects.select_for_update().select_related('event').filter(
            event_id=event_id).first()
        if not config:
            fail('not_found', 'Настройки оценивания не найдены.', 404)
        if config.event.type not in (Event.PREDEFENSE, Event.DEFENSE):
            fail('not_evaluable_type', 'Публикация результатов доступна только для предзащиты и защиты.', 422)
        if config.status != 'closed':
            fail('event_not_closed', 'Сначала закройте приём оценок.', 409)
        if config.results_published_at is None:
            config.results_published_at = timezone.now()
            config.save(update_fields=['results_published_at', 'updated_at'])
            audit(request.user, 'event_results_published', config.event,
                  after={'results_published_at': config.results_published_at.isoformat()})
        return Response({'event_id': config.event_id,
                         'results_published_at': config.results_published_at})


class PublicEventResults(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['evaluation'], summary='Опубликованный рейтинг команд мероприятия',
        responses=inline_serializer(name='PublicEventResultsResponse', fields={
            'event_id': serializers.IntegerField(), 'title': serializers.CharField(),
            'type': serializers.CharField(), 'event_date': serializers.DateField(),
            'results_published_at': serializers.DateTimeField(), 'passing_score': serializers.IntegerField(allow_null=True),
            'results': serializers.ListField(child=serializers.JSONField()),
        }),
    )
    def get(self, request, event_id):
        event = Event.objects.filter(pk=event_id, publication_status='published').first()
        if not event:
            fail('not_found', 'Мероприятие не найдено.', 404)
        config = EventEvaluation.objects.filter(event=event, status='closed').first()
        if not config or config.results_published_at is None:
            fail('results_not_published', 'Итоги ещё не опубликованы.', 409)

        rows = []
        participations = event.event_teams.select_related('team__project', 'section').prefetch_related(
            'evaluations__scores')
        for item in participations:
            submitted = [evaluation for evaluation in item.evaluations.all()
                         if evaluation.status == 'submitted']
            totals = [evaluation.total for evaluation in submitted]
            total = sum(totals) / len(totals) if totals and not item.absent else None
            experts_count = item.section.expert_assignments.count() if item.section_id else 0
            if item.section_id:
                submitted_expert_ids = {evaluation.expert_id for evaluation in submitted}
                assigned_expert_ids = set(item.section.expert_assignments.values_list('user_id', flat=True))
                experts_count = len(submitted_expert_ids | assigned_expert_ids)
            rows.append({
                'team_id': item.team_id,
                'team_title': item.team.project.project_name,
                'total': total,
                'submitted': len(submitted),
                'experts': experts_count,
                'incomplete': len(submitted) < experts_count,
                'absent': item.absent,
                'passed': (bool(not item.absent and total is not None and total >= config.passing_score)
                           if event.type == Event.PREDEFENSE else None),
            })
        rows.sort(key=lambda row: (row['total'] is None, -(row['total'] or 0), row['team_title'].casefold(), row['team_id']))
        previous_total = object()
        rank = 0
        for position, row in enumerate(rows, start=1):
            if row['total'] is not None and row['total'] == previous_total:
                row['rank'] = rank
            else:
                rank = position
                row['rank'] = rank
            previous_total = row['total']
        return Response({
            'event_id': event.id,
            'title': event.title,
            'type': event.type,
            'event_date': event.event_date,
            'results_published_at': config.results_published_at,
            'passing_score': config.passing_score if event.type == Event.PREDEFENSE else None,
            'results': rows,
        })


@document_api_view('evaluation', 'Команды, прошедшие предзащиту', ('get',))
class PassedTeams(OrganizerAPIView):
    def get(self, request, event_id):
        event = Event.objects.filter(pk=event_id, type=Event.PREDEFENSE).first()
        if not event:
            fail('invalid_source', 'Источник должен быть предзащитой.', 422)
        config = getattr(event, 'evaluation_config', None)
        if not config or config.status != 'closed':
            fail('source_not_closed', 'Сначала завершите приём оценок предзащиты.', 409)
        teams = EventResults().get(request, event_id).data['results']
        return Response({'event_id': event.id, 'passing_score': config.passing_score, 'max_score': config.template.max_score,
                         'source_already_used': EventEvaluation.objects.filter(source_event=event).exists(),
                         'teams': [{'team_id': x['team_id'], 'team_title': x['team_title'], 'total': x['total'], 'submitted': x['submitted'], 'experts': x['experts'], 'absent': x['absent'], 'passed': x['passed']} for x in teams], 'warnings': []})


@document_api_view('evaluation', 'Данные аудитории для печати', ('get',))
class PrintSection(OrganizerAPIView):
    def get(self, request, section_id):
        section = EventSection.objects.select_related('event__evaluation_config__template').filter(pk=section_id).first()
        if not section:
            fail('not_found', 'Аудитория не найдена.', 404)
        config = section.event.evaluation_config
        criteria = config.template.criteria.prefetch_related('levels').all()
        teams = section.event_teams.select_related('team__project').all()
        return Response({'event_id': section.event_id, 'section_id': section.id, 'room': section.room,
                         'criteria': [{'id': c.id, 'title': c.title, 'max_score': c.max_score} for c in criteria],
                         'teams': [{'event_team_id': x.id, 'team_id': x.team_id, 'team_title': x.team.project.project_name, 'position': x.position} for x in teams]})


@document_api_view('evaluation', 'Мероприятия эксперта', ('get',))
class ExpertEvents(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_role(request.user, 'expert'):
            fail('permission_denied', 'Раздел доступен экспертам.', 403)
        events = Event.objects.filter(sections__expert_assignments__user=request.user, evaluation_config__status__in=['open', 'closed']).distinct().order_by('event_date')
        return Response([{'event_id': e.id, 'title': e.title, 'event_date': e.event_date,
                          'sections': [{'id': s.id, 'room': s.room, 'teams_count': s.event_teams.exclude(absent=True).count(),
                                       'evaluated': Evaluation.objects.filter(event_team__section=s, expert=request.user, status='submitted').count()} for s in e.sections.filter(expert_assignments__user=request.user)]} for e in events])


class ExpertEventRegistrationView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['expert registration'], summary='Зарегистрироваться экспертом', request=None,
        responses={200: inline_serializer(name='ExistingExpertRegistration', fields={
            'id': serializers.IntegerField(), 'event_id': serializers.IntegerField(),
            'status': serializers.CharField(), 'reminder_sent_at': serializers.DateTimeField(allow_null=True),
        }), 201: inline_serializer(name='CreatedExpertRegistration', fields={
            'id': serializers.IntegerField(), 'event_id': serializers.IntegerField(),
            'status': serializers.CharField(), 'reminder_sent_at': serializers.DateTimeField(allow_null=True),
        })},
    )
    def post(self, request, event_id):
        if not has_role(request.user, 'expert'):
            fail('permission_denied', 'Регистрироваться на мероприятие могут эксперты.', 403)
        if not request.user.email:
            fail('email_required', 'Для регистрации эксперта укажите email в профиле.', 422)
        event = Event.objects.filter(pk=event_id, type__in=[Event.PREDEFENSE, Event.DEFENSE]).first()
        if not event:
            fail('not_found', 'Мероприятие не найдено.', 404)
        if event.publication_status != 'published':
            fail('event_not_published', 'Регистрация доступна после публикации мероприятия.', 409)
        start = timezone.make_aware(
            datetime.combine(event.event_date, event.start_time), timezone.get_current_timezone())
        if start <= timezone.now():
            fail('registration_closed', 'Регистрация на мероприятие завершена.', 409)
        config = getattr(event, 'evaluation_config', None)
        if not config or config.status != 'draft':
            fail('registration_closed', 'Регистрация завершена после открытия оценивания.', 409)
        registration, created = ExpertEventRegistration.objects.get_or_create(
            event=event, user=request.user)
        if not created and registration.status == 'declined':
            registration.status = 'registered'
            registration.reminder_sent_at = None
            registration.save(update_fields=['status', 'reminder_sent_at', 'updated_at'])
            created = True
        return Response({
            'id': registration.id,
            'event_id': event.id,
            'status': registration.status,
            'reminder_sent_at': registration.reminder_sent_at,
        }, status=201 if created else 200)


class EventExpertRegistrations(OrganizerAPIView):
    @extend_schema(
        tags=['expert registration'], summary='Регистрации экспертов мероприятия',
        responses=inline_serializer(name='EventExpertRegistration', fields={
            'id': serializers.IntegerField(), 'user_id': serializers.IntegerField(),
            'username': serializers.CharField(), 'full_name': serializers.CharField(),
            'email': serializers.EmailField(allow_blank=True), 'status': serializers.CharField(),
            'registered_at': serializers.DateTimeField(), 'reminder_sent_at': serializers.DateTimeField(allow_null=True),
        }, many=True),
    )
    def get(self, request, event_id):
        event = Event.objects.filter(pk=event_id).first()
        if not event:
            fail('not_found', 'Мероприятие не найдено.', 404)
        registrations = ExpertEventRegistration.objects.filter(event=event).select_related('user')
        return Response([{
            'id': row.id,
            'user_id': row.user_id,
            'username': row.user.username,
            'full_name': row.user.get_full_name() or row.user.username,
            'email': row.user.email,
            'status': row.status,
            'registered_at': row.created_at,
            'reminder_sent_at': row.reminder_sent_at,
        } for row in registrations])


class MyExpertRegistrations(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['expert registration'], summary='Мои регистрации эксперта',
        responses=inline_serializer(name='MyExpertRegistration', fields={
            'id': serializers.IntegerField(), 'event_id': serializers.IntegerField(),
            'title': serializers.CharField(), 'event_date': serializers.DateField(),
            'start_time': serializers.TimeField(), 'end_time': serializers.TimeField(),
            'place': serializers.CharField(), 'status': serializers.CharField(),
            'reminder_sent_at': serializers.DateTimeField(allow_null=True),
            'assignment': serializers.JSONField(allow_null=True),
        }, many=True),
    )
    def get(self, request):
        if not has_role(request.user, 'expert'):
            fail('permission_denied', 'Раздел доступен экспертам.', 403)
        registrations = ExpertEventRegistration.objects.filter(user=request.user).select_related('event')
        rows = []
        for registration in registrations:
            event = registration.event
            section = EventSection.objects.filter(
                event=event, expert_assignments__user=request.user).first()
            sessions = []
            if section:
                from schedule.models import EventSlot
                slots = EventSlot.objects.filter(
                    section=section, assignment__event_team__section=section
                ).select_related('assignment__event_team__team__project').order_by('starts_at')
                sessions = [{
                    'team_id': slot.assignment.event_team.team_id,
                    'team_title': slot.assignment.event_team.team.project.project_name,
                    'starts_at': slot.starts_at,
                    'ends_at': slot.ends_at,
                } for slot in slots]
            rows.append({
                'id': registration.id,
                'event_id': event.id,
                'title': event.title,
                'event_date': event.event_date,
                'start_time': event.start_time,
                'end_time': event.end_time,
                'place': event.place,
                'status': registration.status,
                'reminder_sent_at': registration.reminder_sent_at,
                'assignment': ({
                    'section_id': section.id,
                    'room': section.room,
                    'address': event.place,
                    'sessions': sessions,
                } if section else None),
            })
        return Response(rows)


class ExpertRegistrationResponse(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['expert registration'], summary='Подтвердить или отклонить участие', request=None,
        responses=inline_serializer(name='ExpertRegistrationStatus', fields={
            'id': serializers.IntegerField(), 'event_id': serializers.IntegerField(), 'status': serializers.CharField(),
        }),
    )
    @transaction.atomic
    def post(self, request, registration_id, action):
        if not has_role(request.user, 'expert'):
            fail('permission_denied', 'Подтверждать участие могут эксперты.', 403)
        if action not in ('confirm', 'decline'):
            fail('not_found', 'Действие не найдено.', 404)
        registration = ExpertEventRegistration.objects.select_for_update().select_related('event').filter(
            pk=registration_id, user=request.user).first()
        if not registration:
            fail('not_found', 'Регистрация эксперта не найдена.', 404)
        if registration.status == 'declined':
            fail('registration_closed', 'Эта регистрация уже отменена. Зарегистрируйтесь повторно.', 409)
        start = timezone.make_aware(
            datetime.combine(registration.event.event_date, registration.event.start_time),
            timezone.get_current_timezone())
        if start <= timezone.now():
            fail('registration_closed', 'Подтвердить или отменить участие уже нельзя.', 409)
        before = registration.status
        registration.status = 'confirmed' if action == 'confirm' else 'declined'
        registration.save(update_fields=['status', 'updated_at'])
        audit(request.user, f'expert_registration_{action}', registration.event,
              before={'status': before}, after={'status': registration.status})
        return Response({'id': registration.id, 'event_id': registration.event_id,
                         'status': registration.status})


@document_api_view('evaluation', 'Аудитория эксперта', ('get',))
class ExpertSection(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, section_id):
        section = EventSection.objects.select_related('event__evaluation_config__template').filter(pk=section_id).first()
        if not section or not section.expert_assignments.filter(user=request.user).exists():
            fail('not_assigned', 'Вы не назначены экспертом этой аудитории.', 403)
        config = section.event.evaluation_config
        teams = section.event_teams.select_related('team__project').order_by('position', 'id')
        return Response({'id': section.id, 'room': section.room, 'evaluation_status': config.status,
                         'criteria': [{'id': c.id, 'title': c.title, 'description': c.description, 'position': c.position, 'max_score': c.max_score, 'levels': [{'score': l.score, 'description': l.description} for l in c.levels.all()]} for c in config.template.criteria.all()],
                         'teams': [{'event_team_id': x.id, 'team_id': x.team_id, 'team_title': x.team.project.project_name,
                                    'position': x.position, 'absent': x.absent,
                                    'my_evaluation': Evaluation.objects.filter(event_team=x, expert=request.user).values_list('status', flat=True).first() or 'none'} for x in teams]})


@document_api_view('evaluation', 'Поиск экспертов', ('get',))
class ExpertSearch(OrganizerAPIView):
    def get(self, request):
        query = request.query_params.get('search', '').strip()
        qs = User.objects.filter(groups__name='expert').filter(
            Q(username__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query)
        ).distinct().order_by('last_name', 'first_name') if len(query) >= 2 else User.objects.none()
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([{'id': user.id, 'username': user.username,
                                                   'full_name': user.get_full_name() or user.username} for user in page])


@document_api_view('evaluation', 'Оценка эксперта по команде', ('get', 'put'), body_methods=('put',))
class ExpertEvaluation(APIView):
    permission_classes = [IsAuthenticated]

    def get_event_team(self, request, event_team_id):
        item = EventTeam.objects.select_related('event__evaluation_config', 'section').filter(pk=event_team_id).first()
        if not item or not item.section_id or not item.section.expert_assignments.filter(user=request.user).exists():
            fail('not_assigned', 'Вы не назначены экспертом этой аудитории.', 403)
        config = getattr(item.event, 'evaluation_config', None)
        if not config or config.status not in ('open', 'closed'):
            fail('event_not_open', 'Приём оценок не открыт.', 409)
        return item, config

    def get(self, request, event_team_id):
        item, _ = self.get_event_team(request, event_team_id)
        evaluation = Evaluation.objects.filter(event_team=item, expert=request.user).prefetch_related('scores').first()
        if not evaluation:
            return Response({'status': 'none', 'scores': [], 'comment': '', 'total': None})
        if evaluation.status == 'submitted':
            return Response(EvaluationSerializer(evaluation).data)
        return Response(EvaluationSerializer(evaluation).data)

    @transaction.atomic
    def put(self, request, event_team_id):
        item, config = self.get_event_team(request, event_team_id)
        if config.status != 'open':
            fail('event_closed', 'Приём оценок закрыт.', 409)
        if item.absent:
            fail('team_absent', 'Команда отмечена как не явившаяся.', 409)
        supplied = request.data.get('scores', [])
        criteria = {c.id: c for c in config.template.criteria.all()}
        scores = {}
        for row in supplied:
            try:
                cid, score = int(row['criterion_id']), int(row['score'])
                criterion = criteria[cid]
            except Exception:
                fail('invalid_score', 'Критерий или балл не найдены.', 422)
            if not criterion.levels.filter(score=score).exists():
                fail('invalid_score', f'Балл {score} не соответствует уровню критерия {cid}.', 422, {'criterion_id': cid})
            scores[cid] = score
        state = request.data.get('status', 'submitted')
        if state not in ('draft', 'submitted'):
            fail('validation_error', 'Статус должен быть draft или submitted.', 400)
        if state == 'submitted' and set(scores) != set(criteria):
            fail('incomplete_evaluation', 'Выберите уровень по каждому критерию.', 422,
                 {'missing_criterion_ids': sorted(set(criteria) - set(scores))})
        evaluation, _ = Evaluation.objects.get_or_create(event_team=item, expert=request.user)
        evaluation.status = state
        evaluation.comment = request.data.get('comment', '')
        evaluation.submitted_at = timezone.now() if state == 'submitted' else evaluation.submitted_at
        evaluation.save()
        EvaluationScore.objects.filter(evaluation=evaluation).delete()
        EvaluationScore.objects.bulk_create([EvaluationScore(evaluation=evaluation, criterion=criteria[cid], score=score) for cid, score in scores.items()])
        return Response(EvaluationSerializer(evaluation).data)


def urlpatterns():
    from django.urls import path
    return [
        path('templates/', TemplateListCreate.as_view()), path('templates/<int:pk>/', TemplateDetail.as_view()),
        path('templates/<int:pk>/duplicate/', TemplateDuplicate.as_view()),
        path('events/<int:event_id>/evaluation/', EventEvaluationSettings.as_view()),
        *[path(f'events/<int:event_id>/{action}/', document_action_view(
            EvaluationTransition, 'post', f'evaluation_{action}_event', f'{action.title()} evaluation'), {'action': action})
          for action in ('open', 'close', 'reopen')],
        path('events/<int:event_id>/sections/', SectionListCreate.as_view()), path('sections/<int:pk>/', SectionDetail.as_view()),
        path('sections/<int:section_id>/experts/', SectionExperts.as_view()), path('sections/<int:section_id>/teams/', SectionTeams.as_view()),
        path('events/<int:event_id>/teams/', EventTeams.as_view()), path('event-teams/<int:pk>/', EventTeamDetail.as_view()),
        path('my/team-events/', MyTeamEvents.as_view()),
        path('events/<int:event_id>/teams/import/', TeamImport.as_view()), path('events/<int:event_id>/results/', EventResults.as_view()),
        path('events/<int:event_id>/results/publish/', PublishEventResults.as_view()),
        path('events/<int:event_id>/public-results/', PublicEventResults.as_view()),
        path('events/<int:event_id>/passed-teams/', PassedTeams.as_view()), path('sections/<int:section_id>/print/', PrintSection.as_view()),
        path('my/events/', ExpertEvents.as_view()), path('my/sections/<int:section_id>/', ExpertSection.as_view()),
        path('events/<int:event_id>/expert-registration/', ExpertEventRegistrationView.as_view()),
        path('events/<int:event_id>/expert-registrations/', EventExpertRegistrations.as_view()),
        path('my/expert-registrations/', MyExpertRegistrations.as_view()),
        path('my/expert-registrations/<int:registration_id>/<str:action>/', ExpertRegistrationResponse.as_view()),
        path('my/event-teams/<int:event_team_id>/evaluation/', ExpertEvaluation.as_view()),
        path('experts/', ExpertSearch.as_view()),
    ]
