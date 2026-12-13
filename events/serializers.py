from django.contrib.auth import get_user_model
from rest_framework import serializers
from .models import Event, Department, AcceleratorTrack, TrackTrainer, TrackEnrollment, TrackMaterial

User = get_user_model()


class EventSerializer(serializers.ModelSerializer):
    evaluation_status = serializers.SerializerMethodField()
    schedule_status = serializers.SerializerMethodField()
    department_id = serializers.PrimaryKeyRelatedField(source='department', queryset=Department.objects.all(), required=False, allow_null=True)

    class Meta:
        model = Event
        fields = ['id', 'type', 'title', 'event_date', 'start_time', 'end_time', 'place', 'description',
                  'publication_status', 'published_at', 'registration_status', 'registration_opens_at',
                  'department_id', 'created_at', 'updated_at', 'evaluation_status', 'schedule_status']
        read_only_fields = ['id', 'publication_status', 'published_at', 'registration_status', 'created_at', 'updated_at', 'evaluation_status', 'schedule_status']

    def get_evaluation_status(self, obj):
        return getattr(getattr(obj, 'evaluation_config', None), 'status', None)

    def get_schedule_status(self, obj):
        return getattr(getattr(obj, 'schedule', None), 'status', None)


class TrainerSerializer(serializers.ModelSerializer):
    user_id = serializers.PrimaryKeyRelatedField(source='user', queryset=User.objects.all())
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = TrackTrainer
        fields = ['id', 'user_id', 'full_name', 'position', 'company']
        read_only_fields = ['id', 'full_name']

    def get_full_name(self, obj):
        return obj.user.get_full_name() or obj.user.username


class TrackSerializer(serializers.ModelSerializer):
    trainers = TrainerSerializer(many=True, read_only=True)
    seats_left = serializers.SerializerMethodField()

    class Meta:
        model = AcceleratorTrack
        fields = ['id', 'event_id', 'role', 'room', 'description', 'capacity', 'position', 'trainers', 'seats_left']
        read_only_fields = ['id', 'event_id', 'trainers', 'seats_left']

    def get_seats_left(self, obj):
        if obj.capacity is None:
            return None
        return max(0, obj.capacity - obj.enrollments.count())


class TrackMaterialSerializer(serializers.ModelSerializer):
    file_name = serializers.SerializerMethodField()

    class Meta:
        model = TrackMaterial
        fields = ['id', 'track_id', 'title', 'file_name', 'size_bytes', 'mime', 'uploaded_by_id', 'uploaded_at']

    def get_file_name(self, obj):
        return obj.file.name.rsplit('/', 1)[-1]


class UserSearchSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    student_group = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'username', 'full_name', 'student_group']

    def get_full_name(self, obj):
        return obj.get_full_name() or obj.username

    def get_student_group(self, obj):
        return getattr(getattr(obj, 'student_profile', None), 'student_group', None)
