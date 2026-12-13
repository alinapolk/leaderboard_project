from datetime import datetime
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from LeaderBoard.common.api_errors import fail
from LeaderBoard.common.permissions import IsOrganizer, has_role
from LeaderBoard.common.openapi import document_api_view, document_action_view
from drf_spectacular.types import OpenApiTypes
from LeaderBoard.models import Student_Teams
from events.models import Event, AuditLog
from evaluations.models import EventEvaluation, EventTeam, EventSection
from .models import EventSchedule, EventSlot, SectionGrid, ScheduleRun, SlotAssignment, SlotUnavailability, EventAdmission
from .services import (generate_slots, apply_slots, get_team_mentors, get_mark_limit, mark_exceeded,
                       audit, build_schedule, as_minutes, from_minutes)


class OrganizerAPIView(APIView):
    permission_classes = [IsAuthenticated, IsOrganizer]


def version_check(request, schedule):
    match = request.headers.get('If-Match')
    if match is not None:
        try:
            expected = int(match.strip('"'))
        except ValueError:
            fail('stale_version', 'Некорректная версия ресурса.', 409)
        if expected != schedule.version:
            fail('stale_version', 'Расписание уже изменено другим организатором.', 409, {'version': schedule.version})


def with_version(response, schedule):
    response['ETag'] = f'"{schedule.version}"'
    return response


def slots_payload(schedule):
    slots = EventSlot.objects.filter(section__event=schedule.event).select_related('section').order_by('section_id', 'starts_at')
    assignments = {a.slot_id: a for a in SlotAssignment.objects.filter(slot__section__event=schedule.event).select_related('event_team__team__project')}
    result = []
    for slot in slots:
        assignment = assignments.get(slot.id)
        result.append({'id': slot.id, 'section_id': slot.section_id, 'starts_at': slot.starts_at.isoformat(), 'ends_at': slot.ends_at.isoformat(),
                       'event_team_id': assignment.event_team_id if assignment else None,
                       'team_title': assignment.event_team.team.project.project_name if assignment else None,
                       'is_pinned': assignment.is_pinned if assignment else False})
    return result


def schedule_payload(schedule, user=None):
    event = schedule.event
    all_assignments = SlotAssignment.objects.filter(slot__section__event=event).select_related('slot', 'event_team__team__project', 'slot__section')
    if user and not has_role(user, 'organizer'):
        team_ids = Student_Teams.objects.filter(student__user=user).values_list('team_id', flat=True)
        all_assignments = all_assignments.filter(event_team__team_id__in=team_ids, event_team__absent=False)
    assignments = [{'slot_id': a.slot_id, 'event_team_id': a.event_team_id, 'team_id': a.event_team.team_id,
                    'team_title': a.event_team.team.project.project_name, 'section_id': a.slot.section_id,
                    'starts_at': a.slot.starts_at.isoformat(), 'ends_at': a.slot.ends_at.isoformat(),
                    'position': a.event_team.position, 'is_pinned': a.is_pinned, 'changed_at': a.changed_at}
                   for a in all_assignments]
    sections = []
    for section in event.sections.all():
        grid = SectionGrid.objects.filter(section=section).first()
        section_slots = EventSlot.objects.filter(section=section).count()
        count = section.event_teams.filter(absent=False).count()
        sections.append({'section_id': section.id, 'room': section.room,
                         'break_start': grid.break_start.isoformat() if grid and grid.break_start else None,
                         'break_minutes': grid.break_minutes if grid else None, 'slots': section_slots, 'teams': count,
                         'limit': max(0, section_slots - count) * (schedule.slot_minutes + schedule.changeover_minutes)})
    teams = event.event_teams.filter(absent=False).select_related('team__project')
    unplaced = [{'event_team_id': item.id, 'team_title': item.team.project.project_name,
                 'reason': 'Нет назначения' if not hasattr(item, 'slot_assignment') else 'Отметки превышают лимит'}
                for item in teams if not hasattr(item, 'slot_assignment')]
    marks = SlotUnavailability.objects.filter(event_team__event=event).select_related('event_team__team__project', 'marked_by')
    if user and not has_role(user, 'organizer'):
        team_ids = Student_Teams.objects.filter(student__user=user, rol='Наставник').values_list('team_id', flat=True)
        marks = marks.filter(event_team__team_id__in=team_ids, marked_by=user)
    return {'event_id': event.id, 'status': schedule.status, 'slot_minutes': schedule.slot_minutes,
            'changeover_minutes': schedule.changeover_minutes, 'marks_closes_at': schedule.marks_closes_at,
            'seed': schedule.seed, 'version': schedule.version, 'sections': sections,
            'slots': slots_payload(schedule) if not user or has_role(user, 'organizer') else [],
            'assignments': assignments,
            'marks': [{'id': m.id, 'event_team_id': m.event_team_id, 'team_title': m.event_team.team.project.project_name,
                       'starts_at': m.starts_at.isoformat(), 'ends_at': m.ends_at.isoformat(),
                       'reason': m.reason, 'review_status': m.review_status, 'author_id': m.marked_by_id} for m in marks],
            'unplaced': unplaced, 'issues': list(schedule.runs.first().issues) if schedule.runs.exists() else []}


@document_api_view('schedule', 'Расписание мероприятия', ('get', 'post', 'patch', 'delete'), body_methods=('post', 'patch'))
class ScheduleResource(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_id):
        try:
            event = Event.objects.prefetch_related('sections').get(pk=event_id)
        except Event.DoesNotExist:
            fail('not_found', 'Мероприятие не найдено.', 404)
        schedule = EventSchedule.objects.filter(event=event).first()
        if not schedule:
            if has_role(request.user, 'organizer'):
                return Response({'event_id': event.id, 'status': None})
            return Response({'event_id': event.id, 'status': None})
        if not has_role(request.user, 'organizer'):
            team_ids = Student_Teams.objects.filter(student__user=request.user).values_list('team_id', flat=True)
            member = EventTeam.objects.filter(event=event, team_id__in=team_ids).exists()
            mentor = Student_Teams.objects.filter(student__user=request.user, rol='Наставник', team_id__in=team_ids).exists()
            if not member or not (mentor or schedule.status == 'published'):
                fail('permission_denied', 'Нет доступа к расписанию.', 403)
            if schedule.status != 'published' and mentor is False:
                fail('permission_denied', 'Расписание ещё не опубликовано.', 403)
        response = Response(schedule_payload(schedule, None if has_role(request.user, 'organizer') else request.user))
        return with_version(response, schedule)

    @transaction.atomic
    def post(self, request, event_id):
        self.check_permissions(request)
        if not has_role(request.user, 'organizer'):
            fail('permission_denied', 'Только организатор может настроить расписание.', 403)
        event = Event.objects.select_for_update().filter(pk=event_id, type__in=[Event.PREDEFENSE, Event.DEFENSE]).first()
        if not event:
            fail('event_type_immutable', 'Расписание доступно только для предзащиты и защиты.', 422)
        config = getattr(event, 'evaluation_config', None)
        if config and config.status != 'draft':
            fail('event_not_draft', 'Расписание можно создать до открытия приёма оценок.', 409)
        if EventSchedule.objects.filter(event=event).exists():
            fail('schedule_exists', 'Расписание уже создано.', 409)
        duration = int(request.data.get('slot_minutes', 0))
        changeover = int(request.data.get('changeover_minutes', 0))
        if duration <= 0 or changeover < 0:
            fail('invalid_time_range', 'Длительность должна быть больше нуля, смена — неотрицательной.', 422)
        deadline = request.data.get('marks_closes_at')
        schedule = EventSchedule.objects.create(event=event, slot_minutes=duration, changeover_minutes=changeover,
                                                marks_closes_at=deadline, created_by=request.user)
        apply_slots(schedule)
        schedule.version += 1
        schedule.save(update_fields=['version', 'updated_at'])
        response = Response(schedule_payload(schedule), status=201)
        return with_version(response, schedule)

    @transaction.atomic
    def patch(self, request, event_id):
        if not has_role(request.user, 'organizer'):
            fail('permission_denied', 'Только организатор может менять сетку.', 403)
        schedule = EventSchedule.objects.select_for_update().filter(event_id=event_id).first()
        if not schedule:
            fail('not_found', 'Расписание не найдено.', 404)
        version_check(request, schedule)
        if schedule.status == 'published':
            fail('grid_locked', 'Опубликованную сетку нельзя изменить.', 409)
        data = request.data
        if 'slot_minutes' in data:
            schedule.slot_minutes = int(data['slot_minutes'])
        if 'changeover_minutes' in data:
            schedule.changeover_minutes = int(data['changeover_minutes'])
        if 'marks_closes_at' in data:
            schedule.marks_closes_at = data['marks_closes_at']
        grids = data.get('sections', [])
        dropped = 0
        old_assignments = list(SlotAssignment.objects.filter(slot__section__event=schedule.event).select_related('slot').values_list('slot__section_id', 'slot__starts_at'))
        for item in grids:
            section = EventSection.objects.filter(pk=item.get('section_id'), event=schedule.event).first()
            if not section:
                fail('not_found', 'Аудитория не найдена.', 404)
            start = item.get('break_start')
            minutes = item.get('break_minutes')
            if bool(start) != (minutes is not None):
                fail('invalid_time_range', 'Для кофебрейка нужны и начало, и длительность.', 422)
            SectionGrid.objects.update_or_create(section=section, defaults={'break_start': start, 'break_minutes': minutes})
        if schedule.slot_minutes <= 0 or schedule.changeover_minutes < 0:
            fail('invalid_time_range', 'Параметры сетки вне допустимого диапазона.', 422)
        if grids or 'slot_minutes' in data or 'changeover_minutes' in data:
            generated = generate_slots(schedule)
            surviving = {(section_id, from_minutes(start)) for section_id, rows in generated.items() for start, _ in rows}
            dropped = sum((section_id, starts_at) not in surviving for section_id, starts_at in old_assignments)
            if schedule.status == 'draft' and dropped and not data.get('confirm_reset'):
                fail('grid_reset_confirmation_required', 'Изменение сетки сбросит часть назначений.', 409, {'assignments_to_review': dropped})
            apply_slots(schedule)
        schedule.version += 1
        schedule.save()
        response = Response({**schedule_payload(schedule), 'dropped_assignments': dropped,
                             'limits_exceeded': [x.id for x in schedule.event.event_teams.all() if x.section_id and get_mark_limit(x)['used'] > get_mark_limit(x)['limit']]})
        return with_version(response, schedule)

    @transaction.atomic
    def delete(self, request, event_id):
        if not has_role(request.user, 'organizer'):
            fail('permission_denied', 'Только организатор может удалить расписание.', 403)
        schedule = EventSchedule.objects.select_for_update().filter(event_id=event_id).first()
        if not schedule:
            fail('not_found', 'Расписание не найдено.', 404)
        version_check(request, schedule)
        if schedule.status == 'published':
            fail('event_not_draft', 'Опубликованное расписание удалить нельзя.', 409)
        if SlotUnavailability.objects.filter(event_team__event=schedule.event).exists() and request.query_params.get('confirm') != 'true':
            fail('schedule_delete_confirmation_required', 'Подтвердите удаление расписания с отметками.', 409)
        schedule.delete()
        return Response(status=204)


@document_api_view('schedule', 'Правило допуска команд', ('get', 'put'), body_methods=('put',))
class AdmissionResource(OrganizerAPIView):
    def get(self, request, event_id):
        admission = EventAdmission.objects.filter(event_id=event_id).first()
        if not admission:
            return Response({'event_id': event_id, 'statuses': [], 'semester_start': None, 'semester_end': None})
        return Response({'event_id': admission.event_id, 'statuses': admission.statuses,
                         'semester_start': admission.semester_start, 'semester_end': admission.semester_end})

    def put(self, request, event_id):
        event = Event.objects.filter(pk=event_id, type=Event.PREDEFENSE).first()
        if not event:
            fail('not_evaluable_type', 'Правило допуска применяется только к предзащите.', 422)
        statuses = request.data.get('statuses', [])
        semester_start = request.data.get('semester_start')
        semester_end = request.data.get('semester_end')
        if not statuses or not semester_start or not semester_end:
            fail('invalid_admission', 'Укажите допущенные статусы и границы семестра.', 422)
        if semester_end < semester_start:
            fail('invalid_admission', 'Конец семестра должен быть не раньше начала.', 422)
        if 'Закрыт' in statuses:
            fail('invalid_admission', 'Команды со статусом «Закрыт» не допускаются.', 422)
        admission, _ = EventAdmission.objects.update_or_create(event=event, defaults={'statuses': statuses,
            'semester_start': semester_start, 'semester_end': semester_end})
        return Response({'event_id': event.id, 'statuses': admission.statuses, 'semester_start': admission.semester_start, 'semester_end': admission.semester_end})


@document_api_view('schedule', 'Команды и правило допуска', ('get',))
class TeamPool(OrganizerAPIView):
    def get(self, request, event_id):
        event = Event.objects.filter(pk=event_id, type=Event.PREDEFENSE).first()
        admission = EventAdmission.objects.filter(event=event).first() if event else None
        if not admission:
            return Response([])
        teams = Teams.objects.select_related('project').all()
        result = []
        for team in teams:
            status_value = team.project.status
            fits = status_value in admission.statuses and status_value != 'Закрыт'
            why = None if fits else (f'Статус «{status_value}» не допущен' if status_value not in admission.statuses else 'Статус «Закрыт» не допускается')
            if admission.semester_start and team.period_start and team.period_start < admission.semester_start:
                fits, why = False, 'Начала работу вне семестра'
            if admission.semester_end and team.period_start and team.period_start > admission.semester_end:
                fits, why = False, 'Начала работу вне семестра'
            result.append({'team_id': team.id, 'team_title': team.project.project_name, 'status': status_value, 'fits': fits, 'why_not': why})
        return Response(result)


@document_api_view('schedule', 'Добавить допущенные команды', ('post',))
class FillTeams(OrganizerAPIView):
    def post(self, request, event_id):
        event = Event.objects.filter(pk=event_id, type=Event.PREDEFENSE).first()
        admission = EventAdmission.objects.filter(event=event).first() if event else None
        if not admission or not admission.statuses:
            fail('invalid_admission', 'Сначала настройте правило допуска.', 422)
        pool = TeamPool().get(request, event_id).data
        added = []
        for row in pool:
            if row['fits']:
                team, created = EventTeam.objects.get_or_create(event=event, team_id=row['team_id'], defaults={'order_source': 'auto'})
                if created:
                    added.append({'event_team_id': team.id, 'team_id': team.team_id, 'team_title': row['team_title']})
        return Response({'added': added})


@document_api_view('schedule', 'Открыть сбор отметок наставников', ('post',))
class CollectMarks(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, event_id):
        schedule = EventSchedule.objects.select_for_update().select_related('event').filter(event_id=event_id).first()
        if not schedule:
            fail('not_found', 'Расписание не найдено.', 404)
        version_check(request, schedule)
        if schedule.event.publication_status != 'published':
            fail('event_not_published', 'Откройте сбор отметок только после публикации мероприятия.', 409)
        teams = schedule.event.event_teams.filter(absent=False)
        missing_sections = teams.filter(section__isnull=True).count()
        if missing_sections:
            fail('teams_without_section', 'Есть команды без аудитории.', 422, {'count': missing_sections})
        for section in schedule.event.sections.all():
            count = section.event_teams.filter(absent=False).count()
            slots = section.slots.count()
            if slots < count:
                fail('not_enough_slots', f'В аудитории {section.room} слотов меньше, чем команд.', 422, {'section_id': section.id, 'slots': slots, 'teams': count})
        if not schedule.marks_closes_at:
            fail('validation_error', 'Укажите дедлайн сбора отметок.', 422)
        schedule.status = 'collecting'
        schedule.version += 1
        schedule.save(update_fields=['status', 'version', 'updated_at'])
        return Response({'status': schedule.status, 'marks_closes_at': schedule.marks_closes_at})


@document_api_view('schedule', 'Отметки недоступности команд', ('get',))
class UnavailabilityList(OrganizerAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_id):
        qs = SlotUnavailability.objects.filter(event_team__event_id=event_id).select_related('event_team__team__project')
        if not has_role(request.user, 'organizer'):
            qs = qs.filter(marked_by=request.user, event_team__team__student_teams__student__user=request.user, event_team__team__student_teams__rol='Наставник').distinct()
        event_team = request.query_params.get('event_team')
        if event_team:
            qs = qs.filter(event_team_id=event_team)
        return Response([{'id': m.id, 'event_team_id': m.event_team_id, 'team_title': m.event_team.team.project.project_name,
                          'starts_at': m.starts_at, 'ends_at': m.ends_at, 'reason': m.reason,
                          'review_status': m.review_status, 'author_id': m.marked_by_id} for m in qs.order_by('starts_at')])


@document_api_view('schedule', 'Отметки недоступности своей команды', ('put',), body_methods=('put',))
class TeamUnavailability(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def put(self, request, event_id, event_team_id):
        schedule = EventSchedule.objects.select_for_update().filter(event_id=event_id).first()
        item = EventTeam.objects.select_related('event').filter(pk=event_team_id, event_id=event_id).first()
        if not item or not schedule:
            fail('not_found', 'Команда или расписание не найдены.', 404)
        version_check(request, schedule)
        if not Student_Teams.objects.filter(team=item.team, student__user=request.user, rol='Наставник').exists():
            fail('not_mentor', 'Вы не наставник этой команды.', 403)
        if not item.section_id:
            fail('teams_without_section', 'Сначала назначьте команде аудиторию.', 422)
        if schedule.status != 'collecting' or timezone.now() >= schedule.marks_closes_at:
            fail('collect_closed', 'Сбор отметок закрыт.', 409)
        proposed = []
        for mark in request.data:
            start = datetime.strptime(mark['starts_at'], '%H:%M').time()
            end = datetime.strptime(mark['ends_at'], '%H:%M').time()
            reason = str(mark.get('reason', '')).strip()
            if end <= start or start < item.event.start_time or end > item.event.end_time:
                fail('invalid_interval', 'Интервал должен быть внутри времени мероприятия.', 422)
            if len(reason) < 3 or len(reason) > 300:
                fail('invalid_interval', 'Причина должна содержать от 3 до 300 символов.', 422)
            proposed.append((start, end, reason))
        exceeded, limit, used = mark_exceeded(item, [(a, b) for a, b, _ in proposed])
        if exceeded:
            fail('mark_limit_exceeded', f'Можно отметить не больше {limit} минут.', 422, {'limit': limit, 'used': used})
        SlotUnavailability.objects.filter(event_team=item, marked_by=request.user).delete()
        SlotUnavailability.objects.bulk_create([SlotUnavailability(event_team=item, starts_at=a, ends_at=b, reason=reason, marked_by=request.user) for a, b, reason in proposed])
        schedule.version += 1
        schedule.save(update_fields=['version', 'updated_at'])
        return Response({'marks': list(SlotUnavailability.objects.filter(event_team=item, marked_by=request.user).values('id', 'starts_at', 'ends_at', 'reason', 'review_status')),
                         'limit': limit, 'used': used})


@document_api_view('schedule', 'Проверка отметки недоступности', ('post',))
class MarkReview(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, mark_id, action):
        mark = SlotUnavailability.objects.select_for_update().select_related('event_team__event').filter(pk=mark_id).first()
        if not mark:
            fail('not_found', 'Отметка не найдена.', 404)
        schedule = EventSchedule.objects.select_for_update().filter(event=mark.event_team.event).first()
        if not schedule:
            fail('not_found', 'Расписание не найдено.', 404)
        version_check(request, schedule)
        if schedule.status not in ('collecting', 'draft'):
            fail('collect_closed', 'Изменять отметки можно во время сбора или разбора.', 409)
        before = {'review_status': mark.review_status}
        mark.review_status = 'accepted' if action == 'accept' else 'rejected'
        mark.reviewed_by = request.user
        mark.reviewed_at = timezone.now()
        mark.save(update_fields=['review_status', 'reviewed_by', 'reviewed_at', 'updated_at'])
        schedule.version += 1
        schedule.save(update_fields=['version', 'updated_at'])
        audit(request.user, f'mark_{action}', mark, before=before, after={'review_status': mark.review_status})
        return with_version(Response({'id': mark.id, 'review_status': mark.review_status}), schedule)


@document_api_view('schedule', 'Построить расписание', ('post',), body_methods=('post',))
class BuildSchedule(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, event_id):
        schedule = EventSchedule.objects.filter(event_id=event_id).first()
        if not schedule:
            fail('not_found', 'Расписание не найдено.', 404)
        version_check(request, schedule)
        run, issues = build_schedule(schedule, request.user, request.data.get('mode', 'full'), request.data.get('seed'), bool(request.data.get('new_seed')))
        schedule.refresh_from_db()
        return with_version(Response({'status': schedule.status, 'seed': schedule.seed, 'run_id': run.id,
                                      'result': run.result, 'assignments': slots_payload(schedule), 'issues': issues}), schedule)


@document_api_view('schedule', 'Назначить команду на слот', ('put',), body_methods=('put',))
class Assignment(APIView):
    permission_classes = [IsAuthenticated, IsOrganizer]

    @transaction.atomic
    def put(self, request, event_id, event_team_id):
        schedule = EventSchedule.objects.select_for_update().filter(event_id=event_id).first()
        item = EventTeam.objects.filter(pk=event_team_id, event_id=event_id).first()
        if not schedule or not item:
            fail('not_found', 'Расписание или команда не найдены.', 404)
        version_check(request, schedule)
        slot = EventSlot.objects.filter(pk=request.data.get('slot_id'), section__event_id=event_id).first()
        if not slot or (item.section_id is not None and slot.section_id != item.section_id):
            fail('slot_not_in_section', 'Слот принадлежит другой аудитории.', 422)
        occupied = SlotAssignment.objects.filter(slot=slot).exclude(event_team=item).select_related('event_team__team').first()
        if occupied:
            fail('slot_occupied', 'Слот уже занят другой командой.', 409, {'other': occupied.event_team_id})
        old_assignment = SlotAssignment.objects.filter(event_team=item).select_related('slot').first()
        before = {'slot_id': old_assignment.slot_id, 'starts_at': old_assignment.slot.starts_at.isoformat()} if old_assignment else None
        item.section_id = slot.section_id
        item.order_source = 'manual'
        item.save(update_fields=['section', 'order_source', 'updated_at'])
        assignment, _ = SlotAssignment.objects.update_or_create(event_team=item, defaults={'slot': slot, 'is_pinned': bool(request.data.get('is_pinned', False)), 'assigned_by': request.user, 'changed_at': timezone.now()})
        if schedule.status == 'published':
            for position, assigned_team in enumerate(EventTeam.objects.filter(section_id=slot.section_id, slot_assignment__slot__starts_at__lte=slot.starts_at).order_by('slot_assignment__slot__starts_at'), 1):
                assigned_team.position = position
                assigned_team.save(update_fields=['position', 'updated_at'])
        schedule.version += 1
        schedule.save(update_fields=['version', 'updated_at'])
        audit(request.user, 'slot_changed', assignment, before=before, after={'slot_id': slot.id, 'starts_at': slot.starts_at.isoformat()})
        return with_version(Response({'event_team_id': item.id, 'slot_id': slot.id, 'is_pinned': assignment.is_pinned}), schedule)


@document_api_view('schedule', 'Обменять команды слотами', ('post',), body_methods=('post',))
class SwapAssignments(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, event_id):
        schedule = EventSchedule.objects.select_for_update().filter(event_id=event_id).first()
        if not schedule:
            fail('not_found', 'Расписание не найдено.', 404)
        version_check(request, schedule)
        try:
            a, b = [SlotAssignment.objects.select_for_update().get(event_team_id=i) for i in (request.data['a'], request.data['b'])]
        except Exception:
            fail('not_found', 'Назначение не найдено.', 404)
        if a.slot.section_id != b.slot.section_id:
            fail('slot_not_in_section', 'Обмен между аудиториями запрещён.', 422)
        a_slot, b_slot = a.slot, b.slot
        a.slot, b.slot = b_slot, a_slot
        a.is_pinned = b.is_pinned = True
        a.assigned_by = b.assigned_by = request.user
        a.changed_at = b.changed_at = timezone.now()
        a.save(); b.save()
        schedule.version += 1
        schedule.save(update_fields=['version', 'updated_at'])
        return with_version(Response({'message': 'Команды поменялись местами и закреплены.'}), schedule)


@document_api_view('schedule', 'Добавить слоты в аудиторию', ('post',), body_methods=('post',))
class AddSlots(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, event_id, section_id):
        schedule = EventSchedule.objects.select_for_update().filter(event_id=event_id).first()
        section = EventSection.objects.filter(pk=section_id, event_id=event_id).first()
        if not schedule or not section:
            fail('not_found', 'Расписание или аудитория не найдены.', 404)
        version_check(request, schedule)
        grid = SectionGrid.objects.filter(section=section).first()
        if not grid or not grid.break_start or not grid.break_minutes:
            fail('not_enough_slots', 'У аудитории нет кофебрейка для добавления слотов.', 422)
        need = int(request.data.get('count', 1))
        step = schedule.slot_minutes + schedule.changeover_minutes
        grid.break_start = from_minutes(max(as_minutes(section.event.start_time), as_minutes(grid.break_start) - need * step))
        grid.break_minutes = max(0, grid.break_minutes - need * step)
        if grid.break_minutes == 0:
            grid.break_start = None
            grid.break_minutes = None
        grid.save()
        apply_slots(schedule)
        run, issues = build_schedule(schedule, request.user, 'fill')
        schedule = EventSchedule.objects.get(pk=schedule.pk)
        return with_version(Response({'added': need, 'run_id': run.id, 'issues': issues, 'schedule': schedule_payload(schedule)}), schedule)


@document_api_view('schedule', 'Опубликовать расписание', ('post',))
class PublishSchedule(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, event_id):
        schedule = EventSchedule.objects.select_for_update().select_related('event').filter(event_id=event_id).first()
        if not schedule:
            fail('not_found', 'Расписание не найдено.', 404)
        version_check(request, schedule)
        if schedule.status != 'draft':
            fail('schedule_incomplete', 'Сначала постройте расписание.', 409)
        missing = schedule.event.event_teams.filter(absent=False).exclude(section__isnull=True).exclude(slot_assignment__isnull=False)
        missing_section = schedule.event.event_teams.filter(absent=False, section__isnull=True).count()
        if missing.exists() or missing_section:
            fail('schedule_incomplete', 'Не у всех команд есть слот.', 409, {'unplaced': missing.count() + missing_section})
        assignments = SlotAssignment.objects.filter(slot__section__event=schedule.event).select_related('slot').order_by('slot__section_id', 'slot__starts_at')
        positions = {}
        for assignment in assignments:
            section_id = assignment.slot.section_id
            positions[section_id] = positions.get(section_id, 0) + 1
            item = assignment.event_team
            item.section_id = section_id
            item.position = positions[section_id]
            item.order_source = 'manual' if assignment.assigned_by_id else 'auto'
            item.save(update_fields=['section', 'position', 'order_source', 'updated_at'])
        schedule.status = 'published'
        schedule.published_at = timezone.now()
        schedule.version += 1
        schedule.save(update_fields=['status', 'published_at', 'version', 'updated_at'])
        AuditLog.objects.create(actor=request.user, action='schedule_published', entity_type='EventSchedule', entity_id=str(schedule.id), event=schedule.event,
                                after={'version': schedule.version})
        return with_version(Response({'status': schedule.status, 'published_at': schedule.published_at}), schedule)


@document_api_view('schedule', 'Расписания моих команд', ('get',))
class MySchedule(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_role(request.user, 'mentor'):
            fail('not_mentor', 'Раздел доступен наставникам.', 403)
        team_ids = Student_Teams.objects.filter(student__user=request.user, rol='Наставник').values_list('team_id', flat=True)
        rows = []
        for item in EventTeam.objects.filter(team_id__in=team_ids).select_related('event__schedule', 'team__project'):
            schedule = getattr(item.event, 'schedule', None)
            rows.append({'event_id': item.event_id, 'event_team_id': item.id, 'team_id': item.team_id,
                         'team_title': item.team.project.project_name, 'status': schedule.status if schedule else None,
                         'marks_closes_at': schedule.marks_closes_at if schedule else None,
                         'slot': item.slot_assignment.slot.starts_at if schedule and schedule.status == 'published' and hasattr(item, 'slot_assignment') else None})
        return Response(rows)


@document_api_view('schedule', 'Выступления моих команд', ('get',))
class MyPerformances(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        team_ids = Student_Teams.objects.filter(student__user=request.user, rol__in=['Студент', 'Наставник']).values_list('team_id', flat=True)
        rows = []
        assignments = SlotAssignment.objects.filter(event_team__team_id__in=team_ids, slot__section__event__schedule__status='published').select_related('slot__section__event__schedule', 'event_team__team__project')
        for assignment in assignments:
            item = assignment.event_team
            event = item.event
            audit_entry = AuditLog.objects.filter(event=event, entity_type='SlotAssignment', entity_id=str(assignment.id), action='slot_changed').order_by('-created_at').first()
            rows.append({'event_id': event.id, 'event_team_id': item.id, 'title': event.title,
                         'team_title': item.team.project.project_name, 'section': assignment.slot.section.room,
                         'starts_at': assignment.slot.starts_at, 'number': item.position,
                         'changed_by_organizer': bool(audit_entry and audit_entry.before),
                         'previous_starts_at': (audit_entry.before or {}).get('starts_at') if audit_entry else None})
        return Response(rows)


def urlpatterns():
    from django.urls import path
    return [
        path('events/<int:event_id>/', ScheduleResource.as_view()),
        path('events/<int:event_id>/collect/', CollectMarks.as_view()), path('events/<int:event_id>/unavailability/', UnavailabilityList.as_view()),
        path('events/<int:event_id>/teams/<int:event_team_id>/unavailability/', TeamUnavailability.as_view()),
        *[path(f'events/<int:event_id>/unavailability/<int:mark_id>/{action}/', document_action_view(
            MarkReview, 'post', f'schedule_mark_{action}', f'{action.title()} unavailability mark'), {'action': action})
          for action in ('accept', 'reject')],
        path('events/<int:event_id>/build/', BuildSchedule.as_view()), path('events/<int:event_id>/assignments/<int:event_team_id>/', Assignment.as_view()),
        path('events/<int:event_id>/swap/', SwapAssignments.as_view()), path('events/<int:event_id>/sections/<int:section_id>/add-slots/', AddSlots.as_view()),
        path('events/<int:event_id>/publish/', PublishSchedule.as_view()), path('events/<int:event_id>/export.xlsx', ScheduleExport.as_view()),
        path('my/', MySchedule.as_view()), path('my/performances/', MyPerformances.as_view()),
    ]


@document_api_view('schedule', 'Выгрузить расписание в XLSX', ('get',),
                   response_types={'get': {
                       'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': OpenApiTypes.BINARY,
                   }})
class ScheduleExport(OrganizerAPIView):
    def get(self, request, event_id):
        from openpyxl import Workbook
        event = Event.objects.filter(pk=event_id).first()
        if not event:
            fail('not_found', 'Мероприятие не найдено.', 404)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Расписание'
        sheet.append(['Аудитория', 'Время', 'Порядок', 'Команда', 'Закреплена'])
        for assignment in SlotAssignment.objects.filter(slot__section__event=event).select_related('slot__section', 'event_team__team__project').order_by('slot__section__room', 'slot__starts_at'):
            sheet.append([assignment.slot.section.room, assignment.slot.starts_at.strftime('%H:%M'), assignment.event_team.position,
                          assignment.event_team.team.project.project_name, 'Да' if assignment.is_pinned else 'Нет'])
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="event-{event.id}-schedule.xlsx"'
        workbook.save(response)
        return response
