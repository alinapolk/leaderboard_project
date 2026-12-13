from django.urls import path
from .api import urlpatterns as evaluation_urlpatterns

app_name = 'evaluations'
urlpatterns = evaluation_urlpatterns()
