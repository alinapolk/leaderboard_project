from datetime import timedelta

import pytest
from django.contrib.auth.models import Group, User
from django.utils import timezone
from rest_framework.test import APIClient

from LeaderBoard.models import Projects, Student_Teams, Students, Teams
from events.models import Event


@pytest.fixture
def users(db):
    organizer = User.objects.create_user(username='test-organizer', password='Organizer-pass-2026!')
    organizer_group, _ = Group.objects.get_or_create(name='organizer')
    organizer.groups.add(organizer_group)

    expert = User.objects.create_user(username='test-expert', password='Expert-pass-2026!')
    expert.email = 'registered-expert@example.test'
    expert.save(update_fields=['email'])
    expert_group, _ = Group.objects.get_or_create(name='expert')
    expert.groups.add(expert_group)
    trainer = User.objects.create_user(username='test-trainer', password='Trainer-pass-2026!')
    mentor = User.objects.create_user(username='test-mentor', password='Mentor-pass-2026!')
    student = User.objects.create_user(username='test-student', password='Student-pass-2026!')
    student_group, _ = Group.objects.get_or_create(name='student')
    mentor.groups.add(student_group)
    student.groups.add(student_group)

    mentor_profile = Students.objects.create(
        login='test-mentor', someone_id='tpu-test-mentor', first_name='Test', last_name='Mentor',
        student_group='TEST-01', direction_name='ИТ', faculty='TEST', user=mentor,
    )
    student_profile = Students.objects.create(
        login='test-student', someone_id='tpu-test-student', first_name='Test', last_name='Student',
        student_group='TEST-01', direction_name='ИТ', faculty='TEST', user=student,
    )

    return {
        'organizer': organizer,
        'expert': expert,
        'trainer': trainer,
        'mentor': mentor,
        'student': student,
        'mentor_profile': mentor_profile,
        'student_profile': student_profile,
    }


@pytest.fixture
def team(users):
    project = Projects.objects.create(project_name='Automated API test project')
    team = Teams.objects.create(project=project)
    Student_Teams.objects.create(team=team, student=users['mentor_profile'], rol='Наставник')
    Student_Teams.objects.create(team=team, student=users['student_profile'], rol='Студент')
    return team


@pytest.fixture
def clients(users):
    result = {}
    for role, user in users.items():
        if isinstance(user, User):
            client = APIClient()
            client.force_authenticate(user)
            result[role] = client
    result['anonymous'] = APIClient()
    return result


def create_template(client, name='Automated test rubric'):
    response = client.post('/api/eval/templates/', {
        'name': name,
        'description': '',
        'criteria': [{
            'title': 'Project readiness',
            'description': '',
            'position': 0,
            'levels': [
                {'score': 0, 'description': 'Not ready'},
                {'score': 5, 'description': 'Ready'},
            ],
        }],
    }, format='json')
    assert response.status_code == 201, response.data
    return response.data


def create_predefense(client, template_id, passing_score=3):
    response = client.post('/api/events/', {
        'title': 'Automated predefense',
        'type': Event.PREDEFENSE,
        'event_date': (timezone.localdate() + timedelta(days=7)).isoformat(),
        'start_time': '10:00',
        'end_time': '11:00',
        'place': 'Test building',
        'description': 'Automated API integration test',
        'evaluation': {'template_id': template_id, 'passing_score': passing_score},
    }, format='json')
    assert response.status_code == 201, response.data
    return response.data


def add_team_to_section(client, event_id, section_id, team_id):
    added = client.post(f'/api/eval/events/{event_id}/teams/', {'team_id': team_id}, format='json')
    assert added.status_code == 201, added.data
    assigned = client.put(
        f'/api/eval/sections/{section_id}/teams/', {'team_ids': [team_id]}, format='json')
    assert assigned.status_code == 200, assigned.data
    return added.data
