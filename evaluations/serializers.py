from rest_framework import serializers
from .models import Template, Criterion, CriterionLevel, EventEvaluation, EventSection, EventTeam, Evaluation, EvaluationScore


class LevelSerializer(serializers.ModelSerializer):
    class Meta:
        model = CriterionLevel
        fields = ['id', 'score', 'description']
        read_only_fields = ['id']


class CriterionSerializer(serializers.ModelSerializer):
    levels = LevelSerializer(many=True)
    max_score = serializers.IntegerField(read_only=True)

    class Meta:
        model = Criterion
        fields = ['id', 'title', 'description', 'position', 'max_score', 'levels']
        read_only_fields = ['id', 'max_score']


class TemplateSerializer(serializers.ModelSerializer):
    criteria = CriterionSerializer(many=True, required=False)
    max_score = serializers.IntegerField(read_only=True)

    class Meta:
        model = Template
        fields = ['id', 'name', 'description', 'status', 'max_score', 'criteria', 'created_at', 'updated_at']
        read_only_fields = ['id', 'status', 'max_score', 'created_at', 'updated_at']


class SectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventSection
        fields = ['id', 'event_id', 'room', 'capacity', 'created_at', 'updated_at']
        read_only_fields = ['id', 'event_id', 'created_at', 'updated_at']


class ScoreSerializer(serializers.ModelSerializer):
    criterion_id = serializers.IntegerField(source='criterion.id')

    class Meta:
        model = EvaluationScore
        fields = ['criterion_id', 'score']


class EvaluationSerializer(serializers.ModelSerializer):
    scores = ScoreSerializer(many=True)
    total = serializers.SerializerMethodField()

    class Meta:
        model = Evaluation
        fields = ['scores', 'comment', 'status', 'total', 'submitted_at']
        read_only_fields = ['total', 'submitted_at']

    def get_total(self, obj):
        return obj.total

