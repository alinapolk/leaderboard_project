from rest_framework.test import APIClient


def test_invited_expert_can_accept_invitation_and_log_in(clients):
    response = clients['organizer'].post('/api/events/invitations/', {
        'email': 'expert@example.test',
        'role': 'expert',
    }, format='json')

    assert response.status_code == 201, response.data
    invitation_token = response.data['token']

    accept = APIClient().post('/api/auth/invitations/accept/', {
        'token': invitation_token,
        'username': 'invited-expert',
        'password': 'V9#eR2!xQa7$wM',
        'first_name': 'Invited',
        'last_name': 'Expert',
    }, format='json')
    assert accept.status_code == 201, accept.data
    assert accept.data['roles'] == ['expert']

    login = APIClient().post('/api/auth/login/', {
        'username': 'invited-expert',
        'password': 'V9#eR2!xQa7$wM',
    }, format='json')
    assert login.status_code == 200, login.data
    assert login.data['need_consent'] is False
    assert login.data['access']


def test_invitation_rejects_non_expert_or_trainer_role(clients):
    response = clients['organizer'].post('/api/events/invitations/', {
        'email': 'student@example.test',
        'role': 'student',
    }, format='json')

    assert response.status_code == 400
    assert response.data['error']['code'] == 'validation_error'
