from datetime import timedelta

from django.utils import timezone

from events.models import Event

from .conftest import add_team_to_section, create_predefense, create_template


def prepare_evaluable_event(clients, users, team):
    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])
    event_id = event['id']

    section = clients['organizer'].post(f'/api/eval/events/{event_id}/sections/', {'room': 'Test room'}, format='json')
    assert section.status_code == 201, section.data
    section_id = section.data['id']
    assigned_team = add_team_to_section(clients['organizer'], event_id, section_id, team.pk)

    experts = clients['organizer'].put(
        f'/api/eval/sections/{section_id}/experts/', {'user_ids': [users['expert'].pk]}, format='json')
    assert experts.status_code == 200, experts.data
    current_experts = clients['organizer'].get(f'/api/eval/sections/{section_id}/experts/')
    assert current_experts.status_code == 200, current_experts.data
    assert current_experts.data == {'user_ids': [users['expert'].pk]}
    return {'event': event, 'section_id': section_id, 'event_team': assigned_team, 'template': template}


def test_event_cannot_open_evaluation_until_ready(clients, users, team):
    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])
    event_id = event['id']
    added_team = clients['organizer'].post(
        f'/api/eval/events/{event_id}/teams/', {'team_id': team.pk}, format='json')
    assert added_team.status_code == 201, added_team.data
    publish = clients['organizer'].post(f'/api/events/{event_id}/publish/', {}, format='json')
    assert publish.status_code == 200, publish.data

    response = clients['organizer'].post(f'/api/eval/events/{event_id}/open/', {}, format='json')
    assert response.status_code == 422, response.data
    assert response.data['error']['code'] == 'event_not_ready'


def test_expert_evaluation_results_and_defense_creation(clients, users, team):
    setup = prepare_evaluable_event(clients, users, team)
    event_id = setup['event']['id']
    section_id = setup['section_id']
    event_team_id = setup['event_team']['event_team_id']

    publish = clients['organizer'].post(f'/api/events/{event_id}/publish/', {}, format='json')
    assert publish.status_code == 200, publish.data
    open_evaluation = clients['organizer'].post(f'/api/eval/events/{event_id}/open/', {}, format='json')
    assert open_evaluation.status_code == 200, open_evaluation.data

    section = clients['expert'].get(f'/api/eval/my/sections/{section_id}/')
    assert section.status_code == 200, section.data
    criterion_id = section.data['criteria'][0]['id']

    incomplete = clients['expert'].put(
        f'/api/eval/my/event-teams/{event_team_id}/evaluation/',
        {'scores': [], 'comment': '', 'status': 'submitted'}, format='json')
    assert incomplete.status_code == 422, incomplete.data
    assert incomplete.data['error']['code'] == 'incomplete_evaluation'

    evaluation = clients['expert'].put(
        f'/api/eval/my/event-teams/{event_team_id}/evaluation/',
        {'scores': [{'criterion_id': criterion_id, 'score': 5}], 'comment': 'Ready', 'status': 'submitted'},
        format='json')
    assert evaluation.status_code == 200, evaluation.data
    assert evaluation.data['total'] == 5

    close = clients['organizer'].post(f'/api/eval/events/{event_id}/close/', {}, format='json')
    assert close.status_code == 200, close.data
    results = clients['organizer'].get(f'/api/eval/events/{event_id}/results/')
    assert results.status_code == 200, results.data
    assert results.data['results'][0]['passed'] is True

    passed = clients['organizer'].get(f'/api/eval/events/{event_id}/passed-teams/')
    assert passed.status_code == 200, passed.data
    assert passed.data['teams'][0]['team_id'] == team.pk

    defense = clients['organizer'].post('/api/events/', {
        'title': 'Automated defense',
        'type': Event.DEFENSE,
        'event_date': (timezone.localdate() + timedelta(days=14)).isoformat(),
        'start_time': '10:00', 'end_time': '11:00',
        'place': 'Test building',
        'evaluation': {'source_event_id': event_id, 'team_ids': [team.pk]},
    }, format='json')
    assert defense.status_code == 201, defense.data
    assert defense.data['type'] == Event.DEFENSE


def test_expert_cannot_read_an_unassigned_section(clients, users, team):
    setup = prepare_evaluable_event(clients, users, team)
    other_expert = clients['mentor']
    response = other_expert.get(f"/api/eval/my/sections/{setup['section_id']}/")

    assert response.status_code == 403, response.data
