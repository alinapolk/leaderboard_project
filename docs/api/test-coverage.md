# Покрытие backend API pytest-тестами

Срез на 14 декабря 2026 года. Таблица связывает основные backend-сценарии с API и существующими тестами. Наличие теста на пользовательский сценарий не означает, что покрыты все ошибки и варианты payload этого endpoint.

| Сценарий | Основные маршруты | Проверяют | Пробелы |
|---|---|---|---|
| Вход и приглашения | `/api/auth/login/`, `/api/events/invitations/`, `/api/auth/invitations/accept/` | `test_invited_expert_can_accept_invitation_and_log_in`, `test_invitation_rejects_non_expert_or_trainer_role` | Согласие и JWT refresh/logout, неверный/истёкший/повторный токен, требования к паролю, все ответы `/me/` и личного рейтинга |
| Мероприятие и анонсы | `/api/events/`, `/api/events/{id}/`, `/publish/`, `/api/announcements/` | `test_non_organizer_cannot_create_an_event`, `test_published_event_appears_in_announcements` | Создание/изменение/удаление черновика, фильтры, валидация времени, блокировка после публикации, анонс по типам и границам дат |
| Акселератор | `/tracks/`, `/enrollment/`, `/materials/`, `/my/trainings/` | `test_accelerator_enrollment_respects_capacity` | Открытие/закрытие окна по времени, смена/отмена регистрации, повторная запись на другое направление, список заявок и материалы: тип, размер, права и скачивание |
| Наставник и участие команды | `/api/eval/events/{id}/teams/`, `/api/eval/my/team-events/` | `test_mentor_registers_linked_team_and_student_sees_event`, `test_mentor_cannot_register_unlinked_team`, `test_mentor_cannot_register_team_before_event_is_published` | Повторная запись, закрытие приёма после открытия оценки, несколько команд/наставников, пользователь без роли, опубликованный результат студента с фактическими оценками |
| Регистрация эксперта | `/expert-registration/`, `/expert-registrations/`, `/my/expert-registrations/`, `/{id}/confirm/`, `/{id}/decline/` | `test_expert_can_register_confirm_and_view_assignment`, `test_non_expert_cannot_register_for_an_event`, `test_expert_confirmation_reminder_is_sent_once` | Отказ и повторная регистрация, отсутствие email, истёкшее окно, повторные/параллельные заявки, доступ другого эксперта к чужой заявке, содержимое и ошибка реального SMTP |
| Аудитории и оценивание | `/templates/`, `/sections/`, `/open/`, `/my/event-teams/{id}/evaluation/`, `/results/` | `test_event_cannot_open_evaluation_until_ready`, `test_expert_evaluation_results_and_defense_creation`, `test_expert_cannot_read_an_unassigned_section`, `test_organizer_can_only_assign_registered_new_experts` | CRUD и блокировка шаблонов, уровни/границы баллов, draft оценки, повторная отправка, снятие/подтверждение неявки, права и ошибки управления командами/аудиториями |
| Публикация результатов | `/results/publish/`, `/public-results/`, `/passed-teams/` | `test_organizer_publishes_final_team_ranking_to_students` | Права неавторизованного пользователя, защита и результат без оценок, неявка/неполные оценки, равные баллы, повторная публикация и сокрытие до закрытия |
| Расписание | `/api/schedule/events/`, `/collect/`, `/unavailability/`, `/build/`, `/assignments/`, `/publish/`, `/my/performances/` | `test_schedule_marks_build_publish_and_student_view`, `test_schedule_rejects_stale_etag` | Правило допуска, ручные назначения/перестановка/добавление слотов, review отметок, конфликт лимита, границы интервалов, неполное расписание, удаление и экспорт XLSX |
| Импорт `Query(6).xlsx` | `manage.py import_query_projects` | семь тестов в `tests/test_project_import.py` | Основные правила dry-run, идемпотентности, placeholders, связей и ошибок проверяются; отдельно можно добавить тесты формата/повреждения файла и больших наборов строк |
| Старые API витрины | `/api/students/`, `/api/teams/`, `/api/projects/`, `/api/leaderboard/`, `/api/activity/`, `/api/medals/` | Прямого endpoint-покрытия в `tests/` нет; проверено только исключение placeholders из выборки и пересчёта рейтинга внутри `test_import_creates_placeholder_profiles_with_null_missing_fields` | Регрессии ответов, фильтров, пагинации, рейтингов, медалей, активности и авторизации |
| OpenAPI | `/api/schema/`, `/api/schema/swagger-ui/` | Генерация `manage.py spectacular --file ... --validate` проверена вручную: 0 warnings, 0 errors | Добавить автоматический тест полноты маршрутов и постепенно заменить `Any` у вручную собранных JSON APIView типизированными сериализаторами |

## Порядок закрытия пробелов

1. Добавить тест на полную публикацию результатов защиты, неявку и пользователя без авторизации.
2. Закрыть граничные случаи регистрации эксперта, включая отказ, повторную регистрацию, отсутствие email и истечение окна.
3. Дополнить сценарии акселератора и расписания отрицательными проверками прав, переходов статусов и границ payload.
4. Добавить endpoint-тесты для legacy API, не меняя существующие контракты и данные.
5. Проверять OpenAPI генерацию в тестовом/CI процессе и типизировать JSON-ответы по мере подключения frontend.
