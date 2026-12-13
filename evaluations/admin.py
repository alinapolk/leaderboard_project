from django.contrib import admin
from .models import Template, Criterion, CriterionLevel, EventEvaluation, EventSection, SectionExpert, EventTeam, Evaluation, EvaluationScore


for model in (Template, Criterion, CriterionLevel, EventEvaluation, EventSection, SectionExpert, EventTeam, Evaluation, EvaluationScore):
    admin.site.register(model)
