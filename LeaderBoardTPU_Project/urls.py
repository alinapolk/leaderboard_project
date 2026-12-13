from django.contrib import admin
from django.urls import path, include
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView
urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/schema/swagger-ui/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/schema/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
    path('api/', include('LeaderBoard.api.urls')),
    path('api/', include('events.urls')),
    path('api/eval/', include('evaluations.urls')),
    path('api/eval/', include('schedule.admission_urls')),
    path('api/schedule/', include('schedule.urls')),
]
