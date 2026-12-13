from datetime import timedelta

from django.utils import timezone

from .conftest import add_team_to_section, create_predefense, create_template
from .test_evaluations import prepare_evaluable_event


def test_schedule_marks_build_publish_and_student_view(clients, users, team):
    setup = prepare_evaluable_event(clients, users, team)
    event_id = setup['event']['id']
    section_id = setup['section_id']
    event_team_id = setup['event_team']['event_team_id']

    schedule = clients['organizer'].post(f'/api/schedule/events/{event_id}/', {
        'slot_minutes': 15,
        'changeover_minutes': 0,
        'marks_closes_at': (timezone.now() + timedelta(days=1)).isoformat(),
    }, format='json')
    assert schedule.status_code == 201, schedule.data

    publish_event = clients['organizer'].post(f'/api/events/{event_id}/publish/', {}, format='json')
    assert publish_event.status_code == 200, publish_event.data
    collect = clients['organizer'].post(f'/api/schedule/events/{event_id}/collect/', {}, format='json')
    assert collect.status_code == 200, collect.data

    marks = clients['mentor'].put(
        f'/api/schedule/events/{event_id}/teams/{event_team_id}/unavailability/',
        [{'starts_at': '10:00', 'ends_at': '10:15', 'reason': 'Course conflict'}], format='json')
    assert marks.status_code == 200, marks.data

    build = clients['organizer'].post(f'/api/schedule/events/{event_id}/build/', {}, format='json')
    assert build.status_code == 200, build.data
    placed = [item for item in build.data['assignments'] if item['event_team_id'] is not None]
    assert len(placed) == 1
    assert placed[0]['starts_at'][:5] != '10:00'

    publish = clients['organizer'].post(f'/api/schedule/events/{event_id}/publish/', {}, format='json')
    assert publish.status_code == 200, publish.data
    performances = clients['student'].get('/api/schedule/my/performances/')
    assert performances.status_code == 200, performances.data
    assert len(performances.data) == 1


def test_schedule_rejects_stale_etag(clients):
    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])
    event_id = event['id']
    section = clients['organizer'].post(f'/api/eval/events/{event_id}/sections/', {'room': 'Version room'}, format='json')
    assert section.status_code == 201, section.data

    created = clients['organizer'].post(f'/api/schedule/events/{event_id}/', {
        'slot_minutes': 15, 'changeover_minutes': 0,
        'marks_closes_at': (timezone.now() + timedelta(days=1)).isoformat(),
    }, format='json')
    assert created.status_code == 201, created.data

    stale = clients['organizer'].patch(
        f'/api/schedule/events/{event_id}/', {'slot_minutes': 20},
        format='json', HTTP_IF_MATCH='"0"')
    assert stale.status_code == 409, stale.data
    assert stale.data['error']['code'] == 'stale_version'
