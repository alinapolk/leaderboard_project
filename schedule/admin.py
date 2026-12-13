from django.contrib import admin
from .models import EventSchedule, SectionGrid, EventSlot, ScheduleRun, SlotAssignment, SlotUnavailability, EventAdmission


for model in (EventSchedule, SectionGrid, EventSlot, ScheduleRun, SlotAssignment, SlotUnavailability, EventAdmission):
    admin.site.register(model)
