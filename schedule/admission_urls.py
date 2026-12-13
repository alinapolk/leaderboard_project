from django.urls import path
from .api import AdmissionResource, TeamPool, FillTeams

app_name = 'schedule_admission'
urlpatterns = [
    path('events/<int:event_id>/admission/', AdmissionResource.as_view()),
    path('events/<int:event_id>/teams/pool/', TeamPool.as_view()),
    path('events/<int:event_id>/teams/fill/', FillTeams.as_view()),
]
