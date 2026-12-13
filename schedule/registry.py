from .models import EventSchedule
from LeaderBoard.models import Student_Teams
from evaluations.models import EventTeam


def schedule_controls_order(event):
    return EventSchedule.objects.filter(event=event).exists()


def schedule_open_guard(event):
    schedule = EventSchedule.objects.filter(event=event).first()
    if not schedule:
        return []
    reasons = []
    if schedule.status != 'published':
        reasons.append({'code': 'schedule_not_published', 'count': 1})
    missing = event.event_teams.filter(absent=False, position__isnull=True).count()
    if missing:
        reasons.append({'code': 'teams_without_position', 'count': missing})
    return reasons


def enrich_schedule_announcement(event, user, payload):
    schedule = EventSchedule.objects.filter(event=event, status='published').first()
    if not schedule:
        return payload
    team_ids = Student_Teams.objects.filter(student__user=user, rol='Студент').values_list('team_id', flat=True)
    event_team = EventTeam.objects.filter(event=event, team_id__in=team_ids).select_related('section', 'slot_assignment__slot').first()
    if event_team and event_team.section_id and hasattr(event_team, 'slot_assignment'):
        payload['my_schedule'] = {'section': event_team.section.room,
                                   'starts_at': event_team.slot_assignment.slot.starts_at.isoformat(),
                                   'position': event_team.position}
    return payload
