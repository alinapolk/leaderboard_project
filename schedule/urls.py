from django.urls import path
from .api import urlpatterns as schedule_urlpatterns

app_name = 'schedule'
urlpatterns = schedule_urlpatterns()
