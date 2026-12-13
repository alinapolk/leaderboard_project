from django.urls import path
from .api import urlpatterns as event_urlpatterns

app_name = 'events'
urlpatterns = event_urlpatterns()
