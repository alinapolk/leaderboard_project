import hashlib
import secrets
import zipfile
from datetime import datetime, timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse
from django.utils import timezone
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from rest_framework import generics, status
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.types import OpenApiTypes
from LeaderBoard.common.api_errors import fail
from LeaderBoard.common.permissions import IsOrganizer, has_role, assign_group
from LeaderBoard.common.pagination import StandardResultsSetPagination
from LeaderBoard.common.openapi import document_api_view
from .models import Event, AcceleratorTrack, TrackTrainer, TrackEnrollment, TrackMaterial, AuditLog
from .models import AccountInvitation
from .extensions import validate_publish, published, enrich_announcement
from .serializers import EventSerializer, TrackSerializer, TrainerSerializer, TrackMaterialSerializer, UserSearchSerializer

User = get_user_model()
MAX_UPLOAD_SIZE = 50 * 1024 * 1024


def audit(actor, action, entity, before=None, after=None, event=None):
    AuditLog.objects.create(actor=actor, action=action, entity_type=entity.__class__.__name__, entity_id=str(entity.pk),
                            event=event or (entity if isinstance(entity, Event) else getattr(entity, 'event', None)),
                            before=before, after=after)


def effective_registration(event):
    now = timezone.localtime()
    starts = timezone.make_aware(datetime.combine(event.event_date, event.start_time), timezone.get_current_timezone())
    if event.registration_status == 'closed' or now >= starts:
        return 'closed'
    if event.registration_status == 'open' or (event.registration_opens_at and now >= event.registration_opens_at):
        return 'open'
    return 'not_opened'


class OrganizerAPIView(APIView):
    permission_classes = [IsAuthenticated, IsOrganizer]


@document_api_view('events', 'Мероприятия', ('get', 'post'), body_methods=('post',))
class EventListCreate(OrganizerAPIView):
    pagination_class = StandardResultsSetPagination

    def get(self, request):
        qs = Event.objects.select_related('evaluation_config', 'schedule')
        for field in ('type', 'publication_status'):
            raw = request.query_params.get(field)
            if raw:
                values = raw.split(',')
                if any(v not in dict(Event.TYPE_CHOICES if field == 'type' else Event.PUBLICATION_CHOICES) for v in values):
                    fail('invalid_filter', f'Недопустимый фильтр {field}.', 400)
                qs = qs.filter(**{f'{field}__in': values})
        if request.query_params.get('evaluation_status'):
            values = request.query_params['evaluation_status'].split(',')
            if any(value not in {'draft', 'open', 'closed'} for value in values):
                fail('invalid_filter', 'Недопустимый статус приёма оценок.', 400)
            qs = qs.filter(evaluation_config__status__in=values)
        if request.query_params.get('year'):
            if not request.query_params['year'].isdigit() or len(request.query_params['year']) != 4:
                fail('invalid_filter', 'Год должен состоять из четырёх цифр.', 400)
            qs = qs.filter(event_date__year=request.query_params['year'])
        if request.query_params.get('period') == 'upcoming':
            qs = qs.filter(event_date__gte=timezone.localdate())
        elif request.query_params.get('period') == 'past':
            qs = qs.filter(event_date__lt=timezone.localdate())
        elif request.query_params.get('period'):
            fail('invalid_filter', 'Недопустимый период.', 400)
        if request.query_params.get('search'):
            qs = qs.filter(Q(title__icontains=request.query_params['search']) | Q(description__icontains=request.query_params['search']))
        ordering = request.query_params.get('ordering', 'event_date')
        if ordering not in {'event_date', '-event_date'}:
            fail('invalid_filter', 'Недопустимая сортировка.', 400)
        qs = qs.order_by(ordering, 'start_time')
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(EventSerializer(page, many=True).data)

    @transaction.atomic
    def post(self, request):
        data = request.data.copy()
        evaluation_data = data.pop('evaluation', None)
        serializer = EventSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        event_type = serializer.validated_data['type']
        if serializer.validated_data['end_time'] <= serializer.validated_data['start_time']:
            fail('invalid_time_range', 'Окончание должно быть позже начала.', 422)
        event = serializer.save(created_by=request.user)
        if event_type in (Event.PREDEFENSE, Event.DEFENSE):
            if evaluation_data:
                from evaluations.services import create_event_evaluation
                create_event_evaluation(event, evaluation_data, request.user)
            else:
                fail('event_not_ready', 'Перед созданием предзащиты или защиты задайте блок evaluation.', 422)
        audit(request.user, 'event_created', event, after=EventSerializer(event).data)
        return Response(EventSerializer(event).data, status=status.HTTP_201_CREATED)


@document_api_view('events', 'Карточка мероприятия', ('get', 'patch', 'delete'), body_methods=('patch',))
class EventDetail(OrganizerAPIView):
    def get_object(self, pk):
        try:
            return Event.objects.select_related('evaluation_config', 'schedule').get(pk=pk)
        except Event.DoesNotExist:
            fail('not_found', 'Мероприятие не найдено.', 404)

    def get(self, request, pk):
        return Response(EventSerializer(self.get_object(pk)).data)

    @transaction.atomic
    def patch(self, request, pk):
        event = self.get_object(pk)
        if event.publication_status != 'draft':
            fail('event_published', 'Опубликованное мероприятие нельзя редактировать.', 409)
        before = EventSerializer(event).data
        if 'type' in request.data and request.data['type'] != event.type:
            fail('event_type_immutable', 'Тип мероприятия нельзя изменить.', 422)
        serializer = EventSerializer(event, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        if obj.end_time <= obj.start_time:
            fail('invalid_time_range', 'Окончание должно быть позже начала.', 422)
        audit(request.user, 'event_updated', event, before=before, after=EventSerializer(obj).data)
        return Response(EventSerializer(obj).data)

    def delete(self, request, pk):
        event = self.get_object(pk)
        if event.publication_status != 'draft':
            fail('event_published', 'Опубликованное мероприятие удалить нельзя.', 409)
        expert_ids = list(User.objects.filter(section_assignments__section__event=event).values_list('id', flat=True).distinct())
        trainer_ids = list(User.objects.filter(track_trainer_assignments__track__event=event).values_list('id', flat=True).distinct())
        audit(request.user, 'event_deleted', event, before=EventSerializer(event).data)
        event.delete()
        for user_id in set(expert_ids):
            user = User.objects.filter(pk=user_id).first()
            if user and not user.section_assignments.exists():
                assign_group(user, 'expert', False)
        for user_id in set(trainer_ids):
            user = User.objects.filter(pk=user_id).first()
            if user and not user.track_trainer_assignments.exists():
                assign_group(user, 'trainer', False)
        return Response(status=204)


@document_api_view('events', 'Публикация мероприятия', ('post',))
class EventPublish(OrganizerAPIView):
    @transaction.atomic
    def post(self, request, pk):
        try:
            event = Event.objects.select_for_update().get(pk=pk)
        except Event.DoesNotExist:
            fail('not_found', 'Мероприятие не найдено.', 404)
        if event.publication_status == 'published':
            return Response(EventSerializer(event).data)
        validate_publish(event)
        event.publication_status = 'published'
        event.published_at = timezone.now()
        event.save(update_fields=['publication_status', 'published_at', 'updated_at'])
        published(event)
        audit(request.user, 'event_published', event, after=EventSerializer(event).data)
        return Response(EventSerializer(event).data)


@document_api_view('events', 'Направления акселератора', ('get', 'post'), body_methods=('post',))
class TrackListCreate(OrganizerAPIView):
    def get(self, request, event_id):
        return Response(TrackSerializer(AcceleratorTrack.objects.filter(event_id=event_id).prefetch_related('trainers__user', 'enrollments'), many=True).data)

    def post(self, request, event_id):
        try:
            event = Event.objects.get(pk=event_id, type=Event.ACCELERATOR, publication_status='draft')
        except Event.DoesNotExist:
            fail('not_accelerator', 'Направления доступны только у черновика акселератора.', 422)
        serializer = TrackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        for key in ('role', 'room'):
            val = serializer.validated_data[key].strip().casefold()
            if AcceleratorTrack.objects.filter(event=event).exists() and AcceleratorTrack.objects.filter(event=event).values_list(key, flat=True):
                if any(x.strip().casefold() == val for x in AcceleratorTrack.objects.filter(event=event).values_list(key, flat=True)):
                    fail('track_conflict', f'Направление с таким значением {key} уже существует.', 409)
        track = serializer.save(event=event)
        return Response(TrackSerializer(track).data, status=201)


@document_api_view('events', 'Направление акселератора', ('patch', 'delete'), body_methods=('patch',))
class TrackDetail(OrganizerAPIView):
    def patch(self, request, pk):
        try:
            track = AcceleratorTrack.objects.select_related('event').get(pk=pk)
        except AcceleratorTrack.DoesNotExist:
            fail('not_found', 'Направление не найдено.', 404)
        if track.event.publication_status != 'draft' and set(request.data.keys()) - {'capacity'}:
            fail('event_published', 'После публикации можно изменить только лимит мест.', 409)
        serializer = TrackSerializer(track, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        for field in ('role', 'room'):
            value = serializer.validated_data.get(field)
            if value and AcceleratorTrack.objects.filter(event=track.event).exclude(pk=track.pk).exists():
                duplicates = AcceleratorTrack.objects.filter(event=track.event).exclude(pk=track.pk).values_list(field, flat=True)
                if any(old.strip().casefold() == value.strip().casefold() for old in duplicates):
                    fail('track_conflict', f'Направление с таким значением {field} уже существует.', 409)
        obj = serializer.save()
        return Response(TrackSerializer(obj).data)

    def delete(self, request, pk):
        track = AcceleratorTrack.objects.filter(pk=pk).first()
        if track is None:
            fail('not_found', 'Направление не найдено.', 404)
        if track.event.publication_status != 'draft':
            fail('event_published', 'Направление опубликованного акселератора нельзя удалить.', 409)
        if track.enrollments.exists():
            fail('track_has_enrollments', 'Нельзя удалить направление с записавшимися студентами.', 409)
        trainers = list(track.trainers.values_list('user_id', flat=True))
        track.delete()
        for user_id in trainers:
            user = User.objects.filter(pk=user_id).first()
            if user and not user.track_trainer_assignments.exists():
                assign_group(user, 'trainer', False)
        return Response(status=204)


@document_api_view('events', 'Назначение тренера направлению', ('post',), body_methods=('post',))
class TrackTrainerCreate(OrganizerAPIView):
    def post(self, request, track_id):
        try:
            track = AcceleratorTrack.objects.get(pk=track_id)
            user = User.objects.get(pk=request.data.get('user_id'))
        except (AcceleratorTrack.DoesNotExist, User.DoesNotExist, TypeError, ValueError):
            fail('not_found', 'Направление или пользователь не найден.', 404)
        serializer = TrainerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        trainer, created = TrackTrainer.objects.get_or_create(track=track, user=user, defaults={
            'position': serializer.validated_data.get('position', 0), 'company': serializer.validated_data.get('company', '')})
        assign_group(user, 'trainer')
        return Response(TrainerSerializer(trainer).data, status=201 if created else 200)


@document_api_view('events', 'Связь тренера с направлением', ('patch', 'delete'), body_methods=('patch',))
class TrainerDetail(OrganizerAPIView):
    def patch(self, request, pk):
        trainer = TrackTrainer.objects.filter(pk=pk).first()
        if trainer is None:
            fail('not_found', 'Тренер не найден.', 404)
        if 'user_id' in request.data:
            fail('invalid_request', 'Пользователя тренера нельзя изменить.', 400)
        serializer = TrainerSerializer(trainer, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return Response(TrainerSerializer(serializer.save()).data)

    def delete(self, request, pk):
        trainer = TrackTrainer.objects.filter(pk=pk).first()
        if trainer is None:
            fail('not_found', 'Тренер не найден.', 404)
        user = trainer.user
        trainer.delete()
        if not TrackTrainer.objects.filter(user=user).exists():
            assign_group(user, 'trainer', False)
        return Response(status=204)


@document_api_view('events', 'Поиск пользователей', ('get',))
class UserSearch(OrganizerAPIView):
    def get(self, request):
        query = request.query_params.get('search', '').strip()
        if len(query) < 2:
            return Response({'count': 0, 'next': None, 'previous': None, 'results': []})
        qs = User.objects.filter(Q(username__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query)).order_by('last_name', 'first_name')
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(UserSearchSerializer(page, many=True).data)


@document_api_view('events', 'Приглашение пользователя', ('post',), body_methods=('post',))
class InvitationCreate(OrganizerAPIView):
    def post(self, request):
        email = str(request.data.get('email', '')).strip().lower()
        role = request.data.get('role')
        if role not in ('expert', 'trainer'):
            fail('validation_error', 'Приглашать можно только экспертов и тренеров.', 400)
        try:
            validate_email(email)
        except ValidationError:
            fail('validation_error', 'Укажите корректный email.', 400)
        if User.objects.filter(email__iexact=email).exists():
            fail('invitation_exists', 'Для этого email уже существует учётная запись.', 409)
        raw_token = secrets.token_urlsafe(32)
        invite = AccountInvitation.objects.create(email=email, role=role,
            token_digest=hashlib.sha256(raw_token.encode()).hexdigest(), invited_by=request.user,
            expires_at=timezone.now() + timedelta(days=7))
        return Response({'id': invite.id, 'email': invite.email, 'role': invite.role,
                         'token': raw_token, 'expires_at': invite.expires_at}, status=201)


@document_api_view('authentication', 'Принятие приглашения', ('post',), body_methods=('post',))
class InvitationAccept(APIView):
    permission_classes = []

    @transaction.atomic
    def post(self, request):
        token = str(request.data.get('token', ''))
        digest = hashlib.sha256(token.encode()).hexdigest()
        invite = AccountInvitation.objects.select_for_update().filter(token_digest=digest, accepted_at__isnull=True,
                                                                       expires_at__gt=timezone.now()).first()
        if not invite:
            fail('invalid_invitation', 'Приглашение недействительно или истекло.', 400)
        username = str(request.data.get('username', '')).strip()
        password = request.data.get('password', '')
        if not username or User.objects.filter(username=username).exists():
            fail('validation_error', 'Укажите уникальный логин.', 400)
        if User.objects.filter(email__iexact=invite.email).exists():
            fail('invitation_exists', 'Для этого email уже создана учётная запись.', 409)
        user = User(username=username, email=invite.email, first_name=request.data.get('first_name', ''),
                    last_name=request.data.get('last_name', ''))
        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            fail('validation_error', 'Пароль не прошёл проверку сложности.', 400, {'password': list(exc.messages)})
        user.set_password(password)
        user.save()
        assign_group(user, invite.role)
        invite.accepted_user = user
        invite.accepted_at = timezone.now()
        invite.save(update_fields=['accepted_user', 'accepted_at'])
        return Response({'id': user.id, 'username': user.username, 'email': user.email,
                         'roles': [invite.role]}, status=201)


@document_api_view('events', 'Список анонсов', ('get',))
class Announcements(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Event.objects.filter(publication_status='published', event_date__gte=timezone.localdate()).prefetch_related('tracks__trainers__user', 'tracks__enrollments')
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        results = []
        for event in page:
            row = EventSerializer(event).data
            row['tracks'] = TrackSerializer(event.tracks.all(), many=True).data if event.type == Event.ACCELERATOR else []
            enrollment = TrackEnrollment.objects.filter(event=event, user=request.user).first()
            row['enrollment'] = {'state': 'enrolled', 'track_id': enrollment.track_id} if enrollment else ({'state': 'available' if effective_registration(event) == 'open' else effective_registration(event), 'track_id': None} if event.type == Event.ACCELERATOR else None)
            row = enrich_announcement(event, request.user, row)
            results.append(row)
        return paginator.get_paginated_response(results)


@document_api_view('events', 'Карточка анонса', ('get',))
class AnnouncementDetail(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        event = Event.objects.filter(pk=pk, publication_status='published', event_date__gte=timezone.localdate()).prefetch_related('tracks__trainers__user').first()
        if not event:
            fail('not_found', 'Анонс не найден.', 404)
        data = EventSerializer(event).data
        data['tracks'] = TrackSerializer(event.tracks.all(), many=True).data if event.type == Event.ACCELERATOR else []
        enrollment = TrackEnrollment.objects.filter(event=event, user=request.user).first()
        data['enrollment'] = {'state': 'enrolled', 'track_id': enrollment.track_id} if enrollment else ({'state': 'available' if effective_registration(event) == 'open' else effective_registration(event), 'track_id': None} if event.type == Event.ACCELERATOR else None)
        return Response(enrich_announcement(event, request.user, data))


@document_api_view('events', 'Управление записью акселератора', ('post',))
class RegistrationControl(OrganizerAPIView):
    def post(self, request, event_id, action):
        if action not in ('open', 'close'):
            fail('not_found', 'Действие записи не найдено.', 404)
        event = Event.objects.filter(pk=event_id, type=Event.ACCELERATOR).first()
        if not event or event.publication_status != 'published':
            fail('event_not_published', 'Сбор отметок/запись можно открыть только у опубликованного акселератора.', 409)
        event.registration_status = 'open' if action == 'open' else 'closed'
        event.save(update_fields=['registration_status', 'updated_at'])
        audit(request.user, f'registration_{action}', event)
        return Response({'registration_status': effective_registration(event)})


@document_api_view('events', 'Запись студента на направление', ('post', 'put', 'delete'), body_methods=('post', 'put'))
class EnrollmentView(APIView):
    permission_classes = [IsAuthenticated]

    def mutate(self, request, event_id, action):
        with transaction.atomic():
            event = Event.objects.select_for_update().filter(pk=event_id, type=Event.ACCELERATOR, publication_status='published').first()
            if not event:
                fail('not_accelerator', 'Запись доступна только в опубликованный акселератор.', 422)
            if not has_role(request.user, 'student'):
                fail('permission_denied', 'Записываться могут только студенты.', 403)
            if effective_registration(event) != 'open':
                fail('registration_closed', 'Запись не открыта или уже закрыта.', 409)
            existing = TrackEnrollment.objects.select_for_update().filter(event=event, user=request.user).first()
            if action == 'delete':
                if existing:
                    existing.delete()
                return Response(status=204)
            track = AcceleratorTrack.objects.select_for_update().filter(pk=request.data.get('track_id'), event=event).first()
            if not track:
                fail('not_found', 'Направление не найдено.', 404)
            if existing and existing.track_id == track.id:
                return Response({'event_id': event.id, 'track_id': track.id})
            occupied = track.enrollments.count()
            if track.capacity is not None and occupied >= track.capacity:
                fail('capacity_exceeded', 'Места закончились, пока вы выбирали.', 409, {'capacity': track.capacity, 'used': occupied})
            if existing and action == 'post':
                fail('already_enrolled', 'Вы уже записаны на другое направление.', 409)
            if existing:
                existing.track = track
                existing.save(update_fields=['track'])
                row = existing
            else:
                row = TrackEnrollment.objects.create(event=event, track=track, user=request.user)
            return Response({'event_id': row.event_id, 'track_id': row.track_id, 'created_at': row.created_at}, status=201 if action == 'post' else 200)

    def post(self, request, event_id):
        return self.mutate(request, event_id, 'post')

    def put(self, request, event_id):
        return self.mutate(request, event_id, 'put')

    def delete(self, request, event_id):
        return self.mutate(request, event_id, 'delete')


@document_api_view('events', 'Список записавшихся студентов', ('get',))
class EnrollmentList(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, track_id):
        track = AcceleratorTrack.objects.filter(pk=track_id).first()
        if not track:
            fail('not_found', 'Направление не найдено.', 404)
        own_trainer = track.trainers.filter(user=request.user).exists()
        if not own_trainer and not has_role(request.user, 'organizer'):
            fail('permission_denied', 'Нет доступа к списку записавшихся.', 403)
        qs = track.enrollments.select_related('user__student_profile').order_by('created_at')
        rows = []
        for enrollment in qs:
            student = getattr(enrollment.user, 'student_profile', None)
            rows.append({'full_name': enrollment.user.get_full_name() or enrollment.user.username,
                         'student_group': getattr(student, 'student_group', None),
                         **({'created_at': enrollment.created_at} if has_role(request.user, 'organizer') else {})})
        return Response(rows)


@document_api_view('events', 'Мои направления тренера', ('get',))
class MyTrainings(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_role(request.user, 'trainer'):
            fail('permission_denied', 'Раздел доступен тренерам.', 403)
        tracks = AcceleratorTrack.objects.filter(trainers__user=request.user).select_related('event').prefetch_related('materials')
        return Response([{'event_id': t.event_id, 'title': t.event.title, 'event_date': t.event.event_date,
                          'room': t.room, 'role': t.role,
                          'can_upload': timezone.localdate() > t.event.event_date or (timezone.localdate() == t.event.event_date and timezone.localtime().time() >= t.event.end_time),
                          'materials': TrackMaterialSerializer(t.materials.all(), many=True).data} for t in tracks])


def verify_material(upload):
    if upload.size > MAX_UPLOAD_SIZE:
        fail('file_too_large', 'Файл больше 50 МБ.', 413)
    head = upload.read(8)
    upload.seek(0)
    if head.startswith(b'%PDF-'):
        return 'application/pdf'
    try:
        with zipfile.ZipFile(upload) as archive:
            if '[Content_Types].xml' in archive.namelist() and any(n.startswith('ppt/') for n in archive.namelist()):
                upload.seek(0)
                return 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
    except Exception:
        pass
    upload.seek(0)
    fail('unsupported_file_type', 'Поддерживаются только файлы PDF и PPTX.', 415)


@document_api_view('events', 'Материалы направления', ('post',), body_methods=('post',),
                   body_media_types={'post': 'multipart/form-data'})
class TrackMaterialListCreate(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, track_id):
        track = AcceleratorTrack.objects.select_related('event').filter(pk=track_id).first()
        if not track or not track.trainers.filter(user=request.user).exists():
            fail('not_trainer', 'Вы не назначены тренером этого направления.', 403)
        end = timezone.make_aware(datetime.combine(track.event.event_date, track.event.end_time), timezone.get_current_timezone())
        if timezone.now() < end:
            fail('event_not_finished', 'Загрузить материал можно после окончания мероприятия.', 409)
        upload = request.FILES.get('file')
        if not upload:
            fail('unsupported_file_type', 'Файл не передан.', 415)
        mime = verify_material(upload)
        material = TrackMaterial.objects.create(track=track, title=request.data.get('title') or upload.name,
                                                file=upload, mime=mime, size_bytes=upload.size, uploaded_by=request.user)
        return Response(TrackMaterialSerializer(material).data, status=201)


@document_api_view('events', 'Материал мероприятия', ('get', 'delete'),
                   response_types={'get': {
                       'application/pdf': OpenApiTypes.BINARY,
                       'application/vnd.openxmlformats-officedocument.presentationml.presentation': OpenApiTypes.BINARY,
                   }})
class MaterialDetail(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        material = TrackMaterial.objects.filter(pk=pk).first()
        if not material:
            fail('not_found', 'Материал не найден.', 404)
        if material.uploaded_by_id != request.user.id and not has_role(request.user, 'organizer'):
            fail('permission_denied', 'Удалить материал может загрузивший тренер или организатор.', 403)
        material.file.delete(save=False)
        material.delete()
        return Response(status=204)

    def get(self, request, pk):
        material = TrackMaterial.objects.select_related('track__event').filter(pk=pk).first()
        if not material:
            fail('not_found', 'Материал не найден.', 404)
        if has_role(request.user, 'organizer') or material.track.trainers.filter(user=request.user).exists():
            allowed = True
        else:
            enrollment = TrackEnrollment.objects.filter(event=material.track.event, track=material.track, user=request.user).exists()
            allowed = enrollment
        if not allowed:
            fail('not_registered', 'Материалы доступны только записанным на это направление.', 403)
        return FileResponse(material.file.open('rb'), as_attachment=True, filename=material.file.name.rsplit('/', 1)[-1], content_type=material.mime)


@document_api_view('events', 'Скачать материал акселератора', ('get',),
                   response_types={'get': {
                       'application/pdf': OpenApiTypes.BINARY,
                       'application/vnd.openxmlformats-officedocument.presentationml.presentation': OpenApiTypes.BINARY,
                   }})
class MaterialDownload(MaterialDetail):
    http_method_names = ['get', 'head', 'options']


@document_api_view('events', 'Материалы мероприятия', ('get',))
class EventMaterials(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_id):
        event = Event.objects.filter(pk=event_id, type=Event.ACCELERATOR).first()
        if not event:
            fail('not_accelerator', 'Материалы доступны только для акселератора.', 422)
        enrollment = TrackEnrollment.objects.filter(event=event, user=request.user).first()
        if not enrollment and not has_role(request.user, 'organizer') and not event.tracks.filter(trainers__user=request.user).exists():
            fail('not_registered', 'Материалы доступны только записанным студентам.', 403)
        qs = TrackMaterial.objects.filter(track=enrollment.track) if enrollment else TrackMaterial.objects.filter(track__event=event, track__trainers__user=request.user) if not has_role(request.user, 'organizer') else TrackMaterial.objects.filter(track__event=event)
        return Response(TrackMaterialSerializer(qs.distinct(), many=True).data)


class AnnouncementMaterials(AnnouncementDetail):
    def get(self, request, pk):
        response = super().get(request, pk)
        return response


def urlpatterns():
    from django.urls import path
    return [
        path('events/', EventListCreate.as_view()), path('events/<int:pk>/', EventDetail.as_view()),
        path('events/<int:pk>/publish/', EventPublish.as_view()),
        path('events/<int:event_id>/tracks/', TrackListCreate.as_view()), path('tracks/<int:pk>/', TrackDetail.as_view()),
        path('tracks/<int:track_id>/trainers/', TrackTrainerCreate.as_view()), path('trainers/<int:pk>/', TrainerDetail.as_view()),
        path('users/', UserSearch.as_view()), path('announcements/', Announcements.as_view()),
        path('events/invitations/', InvitationCreate.as_view()), path('auth/invitations/accept/', InvitationAccept.as_view()),
        path('announcements/<int:pk>/', AnnouncementDetail.as_view()), path('my/trainings/', MyTrainings.as_view()),
        path('events/<int:event_id>/registration/<str:action>/', RegistrationControl.as_view()),
        path('events/<int:event_id>/enrollment/', EnrollmentView.as_view()), path('tracks/<int:track_id>/enrollments/', EnrollmentList.as_view()),
        path('tracks/<int:track_id>/materials/', TrackMaterialListCreate.as_view()), path('materials/<int:pk>/', MaterialDetail.as_view()),
        path('events/<int:event_id>/materials/', EventMaterials.as_view()), path('materials/<int:pk>/download/', MaterialDownload.as_view()),
    ]
