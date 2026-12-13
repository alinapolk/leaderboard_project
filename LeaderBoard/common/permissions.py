from rest_framework.permissions import BasePermission
from django.contrib.auth.models import Group
from LeaderBoard.models import Student_Teams


def has_role(user, role):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser and role == 'organizer':
        return True
    if user.groups.filter(name=role).exists():
        if role == 'student':
            from LeaderBoard.models import Students
            return Students.objects.filter(user=user).exists()
        return True
    if role == 'mentor':
        return Student_Teams.objects.filter(student__user=user, rol='Наставник').exists()
    return False


def assign_group(user, role, enabled=True):
    group, _ = Group.objects.get_or_create(name=role)
    if enabled:
        user.groups.add(group)
    else:
        user.groups.remove(group)


class IsOrganizer(BasePermission):
    def has_permission(self, request, view):
        return has_role(request.user, 'organizer')


class IsExpertOfSection(BasePermission):
    def has_object_permission(self, request, view, obj):
        section = getattr(obj, 'section', None) or getattr(getattr(obj, 'event_team', None), 'section', None)
        return bool(section and section.expert_assignments.filter(user=request.user).exists())


class IsTrainerOfTrack(BasePermission):
    def has_object_permission(self, request, view, obj):
        track = getattr(obj, 'track', obj)
        return track.trainers.filter(user=request.user).exists()


class IsMentorOfTeam(BasePermission):
    def has_object_permission(self, request, view, obj):
        event_team = getattr(obj, 'event_team', obj)
        return Student_Teams.objects.filter(team=event_team.team, student__user=request.user, rol='Наставник').exists()
