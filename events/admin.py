from django.contrib import admin
from .models import Department, Event, AcceleratorTrack, TrackTrainer, TrackEnrollment, TrackMaterial, AuditLog, AccountInvitation, ExpertEventRegistration


admin.site.register(Department)
admin.site.register(Event)
admin.site.register(AcceleratorTrack)
admin.site.register(TrackTrainer)
admin.site.register(TrackEnrollment)
admin.site.register(TrackMaterial)
admin.site.register(AuditLog)
admin.site.register(AccountInvitation)
admin.site.register(ExpertEventRegistration)
