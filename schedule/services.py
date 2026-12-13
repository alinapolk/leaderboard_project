import hashlib
import json
import random
from datetime import datetime, time, timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from LeaderBoard.models import Student_Teams
from LeaderBoard.common.api_errors import fail
from events.models import Event, AuditLog
from evaluations.models import EventEvaluation, EventTeam, EventSection
from .models import EventSchedule, EventSlot, SectionGrid, SlotAssignment, SlotUnavailability, ScheduleRun


def as_minutes(value):
    return value.hour * 60 + value.minute


def from_minutes(value):
    return time(value // 60, value % 60)


def generate_slots(schedule, sections=None):
    event = schedule.event
    start, end = as_minutes(event.start_time), as_minutes(event.end_time)
    duration, step = schedule.slot_minutes, schedule.slot_minutes + schedule.changeover_minutes
    result = {}
    for section in sections or event.sections.all():
        grid = SectionGrid.objects.filter(section=section).first()
        break_start = as_minutes(grid.break_start) if grid and grid.break_start else None
        break_end = break_start + grid.break_minutes if grid and grid.break_minutes is not None else None
        slots = []
        current = start
        while current + duration <= end:
            if break_start is not None and current < break_end and current + duration > break_start:
                current = break_end
                continue
            slots.append((current, current + duration))
            current += step
        result[section.id] = slots
    return result


def apply_slots(schedule, grids=None):
    generated = generate_slots(schedule)
    existing = {(slot.section_id, slot.starts_at): slot for slot in EventSlot.objects.filter(section__event=schedule.event).select_related('assignment')}
    current_assignments = []
    for slot in existing.values():
        if hasattr(slot, 'assignment'):
            current_assignments.append((slot.assignment.event_team_id, slot.section_id, slot.starts_at, slot.assignment))
    EventSlot.objects.filter(section__event=schedule.event).delete()
    new_by_start = {}
    for section_id, slots in generated.items():
        for start, end in slots:
            obj = EventSlot.objects.create(section_id=section_id, starts_at=from_minutes(start), ends_at=from_minutes(end))
            new_by_start[(section_id, obj.starts_at)] = obj
    if schedule.status == 'draft':
        for event_team_id, section_id, starts_at, old_assignment in current_assignments:
            new_slot = new_by_start.get((section_id, starts_at))
            if new_slot:
                SlotAssignment.objects.create(slot=new_slot, event_team_id=event_team_id, is_pinned=old_assignment.is_pinned,
                                              assigned_by_id=old_assignment.assigned_by_id, run_id=old_assignment.run_id)
    return generated


def get_team_mentors(team_id):
    return list(Student_Teams.objects.filter(team_id=team_id, rol='Наставник', student__user__isnull=False).values_list('student__user_id', flat=True))


def mentor_conflict(a, b):
    return bool(set(get_team_mentors(a.team_id)) & set(get_team_mentors(b.team_id)))


def get_mark_limit(event_team):
    if not event_team.section_id:
        return {'limit': 0, 'used': 0, 'slots': 0, 'teams': 0}
    schedule = event_team.event.schedule
    slots = list(EventSlot.objects.filter(section=event_team.section).order_by('starts_at'))
    teams_count = event_team.section.event_teams.filter(absent=False).count()
    step = schedule.slot_minutes + schedule.changeover_minutes
    limit = max(0, len(slots) - teams_count) * step
    marks = event_team.unavailability_marks.exclude(review_status='rejected')
    used_slots = set()
    for mark in marks:
        start, end = as_minutes(mark.starts_at), as_minutes(mark.ends_at)
        for slot in slots:
            if start < as_minutes(slot.ends_at) and end > as_minutes(slot.starts_at):
                used_slots.add(slot.id)
    return {'limit': limit, 'used': len(used_slots) * step, 'slots': len(slots), 'teams': teams_count}


def mark_exceeded(event_team, proposed):
    limits = get_mark_limit(event_team)
    slots = list(EventSlot.objects.filter(section=event_team.section))
    step = event_team.event.schedule.slot_minutes + event_team.event.schedule.changeover_minutes
    unavailable = set()
    for start, end in proposed:
        a, b = as_minutes(start), as_minutes(end)
        for slot in slots:
            if a < as_minutes(slot.ends_at) and b > as_minutes(slot.starts_at):
                unavailable.add(slot.id)
    used = len(unavailable) * step
    return used > limits['limit'], limits['limit'], used


def audit(actor, action, entity, before=None, after=None):
    event = (getattr(entity, 'event', None) or getattr(getattr(entity, 'event_team', None), 'event', None)
             or getattr(getattr(entity, 'schedule', None), 'event', None))
    AuditLog.objects.create(actor=actor, action=action, entity_type=entity.__class__.__name__, entity_id=str(entity.pk),
                            event=event, before=before, after=after)


@transaction.atomic
def build_schedule(schedule, actor, mode='full', seed=None, new_seed=False):
    schedule = EventSchedule.objects.select_for_update().select_related('event').get(pk=schedule.pk)
    if schedule.status not in ('collecting', 'draft'):
        fail('collect_closed', 'Сбор отметок закрыт или расписание нельзя построить.', 409)
    if mode not in ('full', 'fill'):
        fail('validation_error', 'Режим должен быть full или fill.', 400)
    if seed is not None:
        schedule.seed = int(seed)
    elif new_seed:
        schedule.seed += 1
    seed = schedule.seed
    teams = list(schedule.event.event_teams.filter(absent=False, section__isnull=False).select_related('team'))
    slots = list(EventSlot.objects.filter(section__event=schedule.event).select_related('section').order_by('section_id', 'starts_at'))
    current = {a.event_team_id: a for a in SlotAssignment.objects.filter(slot__section__event=schedule.event).select_related('slot')}
    if mode == 'fill':
        fixed = {team_id: assignment for team_id, assignment in current.items()}
    else:
        fixed = {team_id: assignment for team_id, assignment in current.items() if assignment.is_pinned}
    eligible_team_ids = {team.id for team in teams}
    slot_by_id = {slot.id: slot for slot in slots}
    fixed = {team_id: assignment for team_id, assignment in fixed.items()
             if team_id in eligible_team_ids and assignment.slot_id in slot_by_id
             and slot_by_id[assignment.slot_id].section_id == next(t.section_id for t in teams if t.id == team_id)}
    fixed_slot_ids = {a.slot_id for a in fixed.values()}
    available_teams = [t for t in teams if t.id not in fixed]
    available_slots = [s for s in slots if s.id not in fixed_slot_ids]
    marks = {t.id: list(t.unavailability_marks.exclude(review_status='rejected')) for t in available_teams}
    input_snapshot = {'teams': [(x.id, x.section_id, x.team_id) for x in teams],
                      'slots': [(x.id, x.section_id, x.starts_at.isoformat()) for x in slots],
                      'marks': [(team_id, [(m.starts_at.isoformat(), m.ends_at.isoformat(), m.review_status) for m in rows]) for team_id, rows in marks.items()],
                      'fixed': sorted(fixed), 'seed': seed}
    input_hash = hashlib.sha256(json.dumps(input_snapshot, sort_keys=True).encode()).hexdigest()
    try:
        from ortools.sat.python import cp_model
    except ImportError:
        fail('solver_unavailable', 'Модуль решателя OR-Tools не установлен.', 503)
    model = cp_model.CpModel()
    x = {}
    tie = {}
    rng = random.Random(seed)
    for team in available_teams:
        for slot in available_slots:
            if slot.section_id != team.section_id:
                continue
            x[(team.id, slot.id)] = model.NewBoolVar(f'x_{team.id}_{slot.id}')
            tie[(team.id, slot.id)] = rng.randint(0, 100)
    for team in available_teams:
        vars_for_team = [var for (team_id, _), var in x.items() if team_id == team.id]
        if vars_for_team:
            model.AddAtMostOne(vars_for_team)
    for slot in available_slots:
        vars_for_slot = [var for (_, slot_id), var in x.items() if slot_id == slot.id]
        if vars_for_slot:
            model.AddAtMostOne(vars_for_slot)
    mentor_ids = {t.id: get_team_mentors(t.team_id) for t in available_teams}
    for i, first in enumerate(available_teams):
        for second in available_teams[i + 1:]:
            if not set(mentor_ids[first.id]) & set(mentor_ids[second.id]):
                continue
            for slot_a in available_slots:
                va = x.get((first.id, slot_a.id))
                if va is None:
                    continue
                for slot_b in available_slots:
                    vb = x.get((second.id, slot_b.id))
                    if vb is None:
                        continue
                    if slot_a.starts_at < slot_b.ends_at and slot_b.starts_at < slot_a.ends_at:
                        model.Add(va + vb <= 1)
    fixed_team_objects = {team.id: team for team in teams if team.id in fixed}
    for team in available_teams:
        for fixed_team_id, assignment in fixed.items():
            if not set(get_team_mentors(team.team_id)) & set(get_team_mentors(fixed_team_objects[fixed_team_id].team_id)):
                continue
            fixed_slot = slot_by_id[assignment.slot_id]
            for slot in available_slots:
                var = x.get((team.id, slot.id))
                if var is not None and slot.starts_at < fixed_slot.ends_at and fixed_slot.starts_at < slot.ends_at:
                    model.Add(var == 0)
    penalty_terms = []
    for (team_id, slot_id), variable in x.items():
        slot = next(s for s in available_slots if s.id == slot_id)
        for mark in marks[team_id]:
            if mark.starts_at < slot.ends_at and mark.ends_at > slot.starts_at:
                penalty = 2 if mark.review_status == 'accepted' else 1
                penalty_terms.append(penalty * variable)
    primary = sum(x.values())
    penalties = sum(penalty_terms) if penalty_terms else 0
    tie_cost = sum(tie[key] * var for key, var in x.items())
    # Lexicographic objective: placement count, then weighted mark violations, then seeded tie-breaking.
    tie_bound = max(1, len(x) * 100 + 1)
    # Each team can contribute at most the total weight of its marks.
    max_penalty = sum((2 if mark.review_status == 'accepted' else 1)
                      for rows in marks.values() for mark in rows)
    placement_weight = (max_penalty + 1) * tie_bound + tie_bound
    model.Maximize(primary * placement_weight - penalties * tie_bound - tie_cost)
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = seed % 2147483647
    solver.parameters.max_time_in_seconds = float(getattr(settings, 'SCHEDULE_SOLVER_TIMEOUT', 10))
    status_code = solver.Solve(model)
    if status_code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        chosen = {}
    else:
        chosen = {team_id: slot_id for (team_id, slot_id), var in x.items() if solver.BooleanValue(var)}
    ScheduleRun.objects.filter(schedule=schedule)
    run_result = 'complete' if status_code == cp_model.OPTIMAL else 'partial'
    issues = []
    for team in available_teams:
        if team.id not in chosen:
            own_slots = [s for s in available_slots if s.section_id == team.section_id]
            unrestricted = [s for s in own_slots if not any(m.starts_at < s.ends_at and m.ends_at > s.starts_at for m in marks[team.id])]
            fixed_mentor_conflict = any(
                set(get_team_mentors(team.team_id)) & set(get_team_mentors(fixed_team_objects[fixed_team_id].team_id))
                and any(s.starts_at < slot_by_id[a.slot_id].ends_at and slot_by_id[a.slot_id].starts_at < s.ends_at for s in own_slots)
                for fixed_team_id, a in fixed.items())
            code = 'all_slots_blocked' if own_slots and not unrestricted else ('mentor_overlap' if fixed_mentor_conflict else 'slot_shortage')
            issues.append({'event_team_id': team.id, 'code': code, 'message': 'Свободного подходящего слота не найдено.'})
    final_slots = {team_id: assignment.slot_id for team_id, assignment in fixed.items()}
    final_slots.update(chosen)
    for team in teams:
        slot_id = final_slots.get(team.id)
        if slot_id is None:
            continue
        slot = slot_by_id[slot_id]
        for mark in team.unavailability_marks.exclude(review_status='rejected'):
            if mark.starts_at < slot.ends_at and mark.ends_at > slot.starts_at:
                issues.append({'event_team_id': team.id, 'mark_id': mark.id, 'code': 'unavailability_violated',
                               'message': 'Назначенный слот пересекается с отметкой наставника.'})
    if len(final_slots) < len(teams):
        run_result = 'partial'
    if status_code == cp_model.UNKNOWN:
        run_result = 'partial'
    run = ScheduleRun.objects.create(schedule=schedule, seed=seed, started_by=actor, result=run_result, issues=issues, input_hash=input_hash)
    SlotAssignment.objects.filter(slot__section__event=schedule.event).exclude(event_team_id__in=list(fixed)).delete()
    for team_id, assignment in fixed.items():
        assignment.run = run
        assignment.save(update_fields=['run'])
    slot_by_id = {s.id: s for s in available_slots}
    team_by_id = {t.id: t for t in available_teams}
    for team_id, slot_id in chosen.items():
        SlotAssignment.objects.update_or_create(event_team_id=team_id, defaults={'slot': slot_by_id[slot_id], 'is_pinned': False, 'assigned_by': None, 'run': run})
    schedule.status = 'draft'
    schedule.built_at = timezone.now()
    schedule.version += 1
    schedule.save(update_fields=['status', 'built_at', 'version', 'updated_at'])
    audit(actor, 'schedule_built', schedule, after={'seed': seed, 'result': run_result, 'unplaced': len(issues)})
    return run, issues
