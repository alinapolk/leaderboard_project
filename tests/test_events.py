from datetime import timedelta

from django.utils import timezone

from events.models import Event
from evaluations.models import EventEvaluation

from .conftest import create_predefense, create_template


def test_non_organizer_cannot_create_an_event(clients):
    response = clients['expert'].post('/api/events/', {
        'title': 'Forbidden event',
        'type': Event.PREDEFENSE,
        'event_date': (timezone.localdate() + timedelta(days=7)).isoformat(),
        'start_time': '10:00',
        'end_time': '11:00',
    }, format='json')

    assert response.status_code == 403


def test_published_event_appears_in_announcements(clients):
    template = create_template(clients['organizer'])
    create_event = clients['organizer'].post('/api/events/', {
        'title': 'Visible predefense',
        'type': Event.PREDEFENSE,
        'event_date': (timezone.localdate() + timedelta(days=7)).isoformat(),
        'start_time': '10:00',
        'end_time': '11:00',
        'place': 'Test building',
        'evaluation': {'template_id': template['id'], 'passing_score': 3},
    }, format='json')
    assert create_event.status_code == 201, create_event.data

    publish = clients['organizer'].post(f"/api/events/{create_event.data['id']}/publish/", {}, format='json')
    assert publish.status_code == 200, publish.data

    announcements = clients['student'].get('/api/announcements/')
    assert announcements.status_code == 200
    assert any(item['id'] == create_event.data['id'] for item in announcements.data['results'])


def test_accelerator_enrollment_respects_capacity(clients, users):
    event_response = clients['organizer'].post('/api/events/', {
        'title': 'Capacity test accelerator',
        'type': Event.ACCELERATOR,
        'event_date': (timezone.localdate() + timedelta(days=7)).isoformat(),
        'start_time': '10:00',
        'end_time': '12:00',
        'place': 'Test building',
    }, format='json')
    assert event_response.status_code == 201, event_response.data
    event_id = event_response.data['id']

    track_response = clients['organizer'].post(f'/api/events/{event_id}/tracks/', {
        'role': 'Backend', 'room': 'Room A', 'description': '', 'capacity': 1,
    }, format='json')
    assert track_response.status_code == 201, track_response.data
    track_id = track_response.data['id']

    trainer_response = clients['organizer'].post(f'/api/tracks/{track_id}/trainers/', {
        'user_id': users['trainer'].id, 'position': 0, 'company': 'Test Co',
    }, format='json')
    assert trainer_response.status_code == 201, trainer_response.data

    publish = clients['organizer'].post(f'/api/events/{event_id}/publish/', {}, format='json')
    assert publish.status_code == 200, publish.data
    open_registration = clients['organizer'].post(f'/api/events/{event_id}/registration/open/', {}, format='json')
    assert open_registration.status_code == 200, open_registration.data

    enrolled = clients['student'].post(f'/api/events/{event_id}/enrollment/', {'track_id': track_id}, format='json')
    assert enrolled.status_code == 201, enrolled.data

    duplicate = clients['student'].post(f'/api/events/{event_id}/enrollment/', {'track_id': track_id}, format='json')
    assert duplicate.status_code == 200, duplicate.data

    capacity = clients['mentor'].post(f'/api/events/{event_id}/enrollment/', {'track_id': track_id}, format='json')
    assert capacity.status_code == 409, capacity.data
    assert capacity.data['error']['code'] == 'capacity_exceeded'


def test_mentor_registers_linked_team_and_student_sees_event(clients, team):
    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])
    publish = clients['organizer'].post(f"/api/events/{event['id']}/publish/", {}, format='json')
    assert publish.status_code == 200, publish.data

    registration = clients['mentor'].post(
        f"/api/eval/events/{event['id']}/teams/", {'team_id': team.team_id}, format='json')
    assert registration.status_code == 201, registration.data

    registered_teams = clients['mentor'].get(f"/api/eval/events/{event['id']}/teams/")
    assert registered_teams.status_code == 200
    assert [row['team_id'] for row in registered_teams.data] == [team.team_id]

    student_events = clients['student'].get('/api/eval/my/team-events/')
    assert student_events.status_code == 200, student_events.data
    row = next(item for item in student_events.data if item['event_id'] == event['id'])
    assert row['team_id'] == team.team_id
    assert row['evaluation_status'] == 'draft'
    assert row['result'] is None

    EventEvaluation.objects.filter(event_id=event['id']).update(status='closed')
    closed_events = clients['student'].get('/api/eval/my/team-events/')
    closed_row = next(item for item in closed_events.data if item['event_id'] == event['id'])
    assert closed_row['result'] == {'total': None, 'absent': False, 'passed': False}


def test_mentor_cannot_register_unlinked_team(clients, users, team):
    from LeaderBoard.models import Projects, Teams

    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])
    assert clients['organizer'].post(f"/api/events/{event['id']}/publish/", {}, format='json').status_code == 200
    unrelated = Teams.objects.create(project=Projects.objects.create(project_name='Unrelated team'))

    response = clients['mentor'].post(
        f"/api/eval/events/{event['id']}/teams/", {'team_id': unrelated.team_id}, format='json')
    assert response.status_code == 403
    assert response.data['error']['code'] == 'permission_denied'


def test_mentor_cannot_register_team_before_event_is_published(clients, team):
    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])

    response = clients['mentor'].post(
        f"/api/eval/events/{event['id']}/teams/", {'team_id': team.team_id}, format='json')
    assert response.status_code == 409
    assert response.data['error']['code'] == 'event_not_published'
