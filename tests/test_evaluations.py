from datetime import timedelta

from django.utils import timezone

from events.models import Event
from evaluations.models import Evaluation, EvaluationScore, EventEvaluation, Template
from LeaderBoard.models import Projects, Teams

from .conftest import add_team_to_section, create_predefense, create_template


def prepare_evaluable_event(clients, users, team):
    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])
    event_id = event['id']

    published = clients['organizer'].post(f'/api/events/{event_id}/publish/', {}, format='json')
    assert published.status_code == 200, published.data
    registration = clients['expert'].post(
        f'/api/eval/events/{event_id}/expert-registration/', {}, format='json')
    assert registration.status_code in (200, 201), registration.data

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


def test_organizer_can_only_assign_registered_new_experts(clients, users, team):
    template = create_template(clients['organizer'])
    event = create_predefense(clients['organizer'], template['id'])
    assert clients['organizer'].post(f"/api/events/{event['id']}/publish/", {}, format='json').status_code == 200
    section = clients['organizer'].post(
        f"/api/eval/events/{event['id']}/sections/", {'room': 'Test room'}, format='json')

    response = clients['organizer'].put(
        f"/api/eval/sections/{section.data['id']}/experts/",
        {'user_ids': [users['expert'].id]}, format='json')
    assert response.status_code == 409
    assert response.data['error']['code'] == 'expert_not_registered'


def test_organizer_publishes_final_team_ranking_to_students(clients, users, team):
    setup = prepare_evaluable_event(clients, users, team)
    event_id = setup['event']['id']
    event_team_id = setup['event_team']['event_team_id']
    section_id = setup['section_id']
    template = setup['template']

    second_team = Teams.objects.create(project=Projects.objects.create(project_name='Lower scored project'))
    absent_team = Teams.objects.create(project=Projects.objects.create(project_name='Absent project'))
    added = clients['organizer'].post(
        f'/api/eval/events/{event_id}/teams/', {'team_id': second_team.team_id}, format='json')
    assert added.status_code == 201, added.data
    absent_added = clients['organizer'].post(
        f'/api/eval/events/{event_id}/teams/', {'team_id': absent_team.team_id}, format='json')
    assert absent_added.status_code == 201, absent_added.data
    assign_teams = clients['organizer'].put(
        f'/api/eval/sections/{section_id}/teams/',
        {'team_ids': [team.team_id, second_team.team_id, absent_team.team_id]}, format='json')
    assert assign_teams.status_code == 200, assign_teams.data
    absent_participation = Event.objects.get(pk=event_id).event_teams.get(team=absent_team)
    absent_participation.absent = True
    absent_participation.save(update_fields=['absent'])

    rubric = Template.objects.get(pk=template['id'])
    criterion_row = rubric.criteria.first()
    winning = Evaluation.objects.create(
        event_team_id=event_team_id, expert=users['expert'], status='submitted', comment='private comment')
    EvaluationScore.objects.create(evaluation=winning, criterion=criterion_row, score=5)
    second_event_team = Event.objects.get(pk=event_id).event_teams.get(team=second_team)
    lower = Evaluation.objects.create(
        event_team=second_event_team, expert=users['expert'], status='submitted')
    EvaluationScore.objects.create(evaluation=lower, criterion=criterion_row, score=0)

    before_close = clients['organizer'].post(f'/api/eval/events/{event_id}/results/publish/', {}, format='json')
    assert before_close.status_code == 409
    assert before_close.data['error']['code'] == 'event_not_closed'

    hidden = clients['student'].get(f'/api/eval/events/{event_id}/public-results/')
    assert hidden.status_code == 409
    assert hidden.data['error']['code'] == 'results_not_published'
    assert clients['anonymous'].get(
        f'/api/eval/events/{event_id}/public-results/').status_code == 401
    assert clients['anonymous'].post(
        f'/api/eval/events/{event_id}/results/publish/', {}, format='json').status_code == 401

    EventEvaluation.objects.filter(event_id=event_id).update(status='closed')
    published = clients['organizer'].post(f'/api/eval/events/{event_id}/results/publish/', {}, format='json')
    assert published.status_code == 200, published.data

    response = clients['student'].get(f'/api/eval/events/{event_id}/public-results/')
    assert response.status_code == 200, response.data
    assert [(row['team_id'], row['rank'], row['total']) for row in response.data['results']] == [
        (team.team_id, 1, 5.0), (second_team.team_id, 2, 0.0), (absent_team.team_id, 3, None),
    ]
    assert response.data['results'][0]['passed'] is True
    assert 'comment' not in response.data['results'][0]
    absent_result = response.data['results'][2]
    assert absent_result['absent'] is True
    assert absent_result['incomplete'] is True
    assert absent_result['passed'] is False
