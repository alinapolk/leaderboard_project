# API контракт для подключения frontend

Статус: контракт текущего backend для локальной интеграции. Источник путей и поведения — Django routes и обработчики приложения. Более подробные правила пользовательских сценариев остаются в [системе мероприятий и оценивания](../01-events-evaluation/frontend.md), [backend мероприятий](../01-events-evaluation/backend.md), [системе расписания](../02-schedule/frontend.md) и [общих соглашениях](../00-common/conventions.md).

> Старый [api_specification.md](../api_specification.md) описывает только legacy read-only витрину. Он не является спецификацией новых систем.

## 1. Подключение

| Настройка | Значение |
|---|---|
| Локальный API | `http://localhost:8000` |
| OpenAPI JSON | `http://localhost:8000/api/schema/` |
| Swagger UI | `http://localhost:8000/api/schema/swagger-ui/` |

OpenAPI содержит все маршруты, включая action, multipart и файловые ответы. Для APIView, которые вручную собирают JSON, отдельные payload-ы и примеры подробно приведены в таблицах ниже.
| Формат | JSON, UTF-8; для выгрузки расписания — XLSX |
| Имена | `snake_case` |
| Даты и время | дата `YYYY-MM-DD`, время `HH:MM`, дата-время ISO 8601 с timezone |
| Пагинация | `?page=1&page_size=50`; максимум `page_size=100`; ответ `{count,next,previous,results}` |

Для запросов, которым нужна авторизация, передавать `Authorization: Bearer <access>`. Все изменяющие JSON запросы должны иметь `Content-Type: application/json`; загрузка файла — `multipart/form-data`.

Время расписания и проверки дедлайнов трактуются в часовом поясе проекта `Asia/Tomsk`. В локальном Compose CORS открыт для разработки; frontend может работать на отдельном localhost-порту.

## 2. Авторизация и профиль

Новые API используют JWT. Доступ определяется ролью и связью пользователя с конкретной аудиторией, направлением или командой. Роли могут сочетаться: `student`, `expert`, `organizer`, `trainer`, `mentor`.

| Метод и путь | Доступ | Назначение |
|---|---|---|
| `POST /api/auth/login/` | публичный | Вход по локальным логину и паролю |
| `POST /api/auth/consent/` | публичный, нужен временный токен | Сохранение согласия студента |
| `POST /api/auth/refresh/` | публичный | Обновление пары JWT по refresh-токену |
| `POST /api/auth/logout/` | JWT | Отзыв refresh-токена |
| `GET /api/auth/me/` | JWT | Текущий пользователь, `roles[]`, профиль студента и согласие |
| `GET /api/auth/me/rating/?period=week\|month\|sem\|all` | JWT | Личный рейтинг |

Запрос входа:

```json
{"username":"demo-organizer","password":"<password>"}
```

Успешный ответ содержит `need_consent`, `access`, `refresh`, `user`. Если требуется согласие, сначала приходит `need_consent: true` и `temp_token`; затем вызвать `/api/auth/consent/`:

```json
{"consent":true,"temp_token":"<temp_token>"}
```

Access-токен действует 30 минут, refresh — 30 дней. При `401` клиент должен один раз обновить токены через `/api/auth/refresh/` и повторить исходный запрос. Ошибки legacy-auth endpoints местами имеют форму `{ "error": "текст" }`; новые доменные endpoints используют общий формат из раздела 5.

## 3. Мероприятия и направления — `/api/events/`

Типы мероприятий: `predefense`, `defense`, `accelerator`. Публикация: `draft`, `published`. Запись и объявления доступны с учётом статуса публикации и дат.

| Метод и путь | Доступ | Назначение |
|---|---|---|
| `GET /api/events/?type=&publication_status=&evaluation_status=&year=&period=&search=&ordering=` | organizer | Список с фильтрами и пагинацией |
| `POST /api/events/` | organizer | Создать мероприятие; для предзащиты и защиты обязательно `evaluation` |
| `GET /api/events/{event_id}/` | organizer | Карточка мероприятия |
| `PATCH /api/events/{event_id}/` | organizer, только черновик | Изменить мероприятие; тип менять нельзя |
| `DELETE /api/events/{event_id}/` | organizer, только черновик | Удалить мероприятие |
| `POST /api/events/{event_id}/publish/` | organizer | Опубликовать |
| `GET, POST /api/events/{event_id}/tracks/` | organizer | Список или создание направлений акселератора |
| `PATCH, DELETE /api/tracks/{track_id}/` | organizer | Изменить или удалить направление |
| `POST /api/tracks/{track_id}/trainers/` | organizer | Добавить тренера (`user_id`, `position`, `company`) |
| `PATCH, DELETE /api/trainers/{trainer_id}/` | organizer | Обновить должность/компанию или удалить связь |
| `GET /api/users/?search=` | organizer | Поиск пользователей, минимум 2 символа |
| `GET /api/announcements/` | JWT | Опубликованные актуальные мероприятия; у акселератора также `tracks` и `enrollment` |
| `GET /api/announcements/{event_id}/` | JWT | Карточка объявления |
| `POST /api/events/{event_id}/registration/open/` или `/close/` | organizer | Открыть или закрыть запись на акселератор |
| `POST, PUT, DELETE /api/events/{event_id}/enrollment/` | студент с JWT | Записаться (`track_id`), сменить направление, отменить запись |
| `GET /api/tracks/{track_id}/enrollments/` | organizer или тренер своего направления | Записавшиеся на направление |
| `GET /api/my/trainings/` | trainer | Свои направления и материалы |
| `POST /api/tracks/{track_id}/materials/` | trainer этого направления | Загрузить PDF/PPTX до 50 МБ после мероприятия; multipart поля `file`, `title` |
| `DELETE /api/materials/{material_id}/` | загрузивший тренер или organizer | Удалить материал |
| `GET /api/events/{event_id}/materials/` | записанный студент, свой тренер или organizer | Список доступных материалов мероприятия |
| `GET /api/materials/{material_id}/download/` | записанный студент, свой тренер или organizer | Скачать файл |
| `POST /api/events/invitations/` | organizer | Создать приглашение эксперту или тренеру: `{email, role}` |
| `POST /api/events/auth/invitations/accept/` | публичный, нужен токен приглашения | Создать локальную учётную запись: `{token, username, password, first_name, last_name}` |

Пример создания предзащиты:

```json
{
  "title":"Предзащита, весна 2027",
  "type":"predefense",
  "event_date":"2027-04-15",
  "start_time":"10:00",
  "end_time":"17:00",
  "place":"Корпус 10",
  "description":"Предзащита проектов",
  "evaluation":{"template_id":1,"passing_score":12}
}
```

Для защиты в `evaluation` нужны `template_id`, `source_event_id` и `team_ids`. Для акселератора объект `evaluation` не передаётся. Создание возвращает объект мероприятия с `id`, статусами и временными полями.

## 4. Оценивание — `/api/eval/`

| Метод и путь | Доступ | Назначение |
|---|---|---|
| `GET, POST /api/eval/templates/` | organizer | Список шаблонов или создать шаблон с `criteria[]` и `levels[]` |
| `GET, PATCH, DELETE /api/eval/templates/{id}/` | organizer | Получить, изменить или удалить незаблокированный шаблон |
| `POST /api/eval/templates/{id}/duplicate/` | organizer | Дублировать шаблон |
| `GET, PUT /api/eval/events/{event_id}/evaluation/` | organizer | Настройки шаблона, статуса, порога и источника защиты |
| `POST /api/eval/events/{event_id}/open/`, `/close/`, `/reopen/` | organizer | Переходы приёма оценок |
| `GET, POST /api/eval/events/{event_id}/sections/` | organizer | Список/создание аудиторий |
| `PATCH, DELETE /api/eval/sections/{section_id}/` | organizer | Изменить или удалить аудиторию |
| `GET, PUT /api/eval/sections/{section_id}/experts/` | organizer | Прочитать или заменить состав экспертов. Новых экспертов можно назначать только после регистрации; подтверждение участия для назначения не требуется. `GET` возвращает `{user_ids:[...]}`, `PUT` принимает `{user_ids:[...]}` |
| `PUT /api/eval/sections/{section_id}/teams/` | organizer | Задать команды и порядок: `{team_ids:[...]}` |
| `GET, POST /api/eval/events/{event_id}/teams/` | organizer, наставник связанной команды | Organizer управляет списком; наставник видит только свои команды и может записать связанную команду на опубликованное мероприятие до открытия оценивания |
| `GET /api/eval/my/team-events/` | студент | Мероприятия своих команд; результаты появляются после закрытия оценивания |
| `POST /api/eval/events/{event_id}/expert-registration/` | эксперт | Зарегистрироваться на опубликованную предзащиту/защиту; в профиле должен быть email |
| `GET /api/eval/events/{event_id}/expert-registrations/` | organizer | Список заявок экспертов и их статусов |
| `GET /api/eval/my/expert-registrations/` | эксперт | Свои заявки, статус, адрес, назначенная аудитория и слоты команд |
| `POST /api/eval/my/expert-registrations/{id}/confirm/` или `/decline/` | эксперт-владелец заявки | Подтвердить либо отклонить участие до начала мероприятия |
| `PATCH, DELETE /api/eval/event-teams/{event_team_id}/` | organizer; эксперт своей аудитории может менять неявку | Отметить неявку или убрать команду |
| `POST /api/eval/events/{event_id}/teams/import/` | organizer | Импорт Excel; `multipart/form-data`, поле `file`, `dry_run` |
| `GET /api/eval/events/{event_id}/results/` | organizer | Внутренние итоги по командам и оценкам |
| `POST /api/eval/events/{event_id}/results/publish/` | organizer | Опубликовать закрытые итоги; повторный вызов идемпотентен |
| `GET /api/eval/events/{event_id}/public-results/` | JWT | Ранжированный список итогов для всех авторизованных пользователей, без комментариев экспертов |
| `GET /api/eval/events/{event_id}/passed-teams/` | organizer | Итоги закрытой предзащиты для подготовки защиты |
| `GET /api/eval/sections/{section_id}/print/` | organizer | Данные для печатного оценочного листа |
| `GET /api/eval/experts/?search=` | organizer | Поиск назначаемых экспертов |
| `GET /api/eval/my/events/` | expert | Мои мероприятия и аудитории |
| `GET /api/eval/my/sections/{section_id}/` | назначенный эксперт | Команды аудитории и критерии |
| `GET, PUT /api/eval/my/event-teams/{event_team_id}/evaluation/` | назначенный эксперт | Получить/сохранить оценку; `PUT` принимает `{scores:[{criterion_id,score}],comment,status}` |

Сохранение оценки с `status: "draft"` сохраняет черновик; `status: "submitted"` отправляет её. Отправка требует балл для каждого критерия, причём балл должен совпадать с одним из уровней критерия. Ответ содержит `scores`, `comment`, `status`, вычисленный `total`, `submitted_at`.

## 5. Расписание — `/api/schedule/`; допуск — `/api/eval/`

| Метод и путь | Доступ | Назначение |
|---|---|---|
| `GET /api/schedule/events/{event_id}/` | JWT; участник команды после публикации или её наставник | Получить расписание с учётом видимости пользователя |
| `POST, PATCH, DELETE /api/schedule/events/{event_id}/` | organizer | Создать, изменить сетку или удалить черновик расписания |
| `GET, PUT /api/eval/events/{event_id}/admission/` | organizer | Правила допуска команд на предзащиту |
| `GET /api/eval/events/{event_id}/teams/pool/` | organizer | Команды витрины и соответствие правилу допуска |
| `POST /api/eval/events/{event_id}/teams/fill/` | organizer | Добавить подходящие команды в мероприятие |
| `POST /api/schedule/events/{event_id}/collect/` | organizer | Открыть сбор отметок наставников |
| `GET /api/schedule/events/{event_id}/unavailability/?event_team=` | organizer; наставник видит свои записи | Список отметок недоступности |
| `PUT /api/schedule/events/{event_id}/teams/{event_team_id}/unavailability/` | наставник этой команды | Полный список отметок, JSON-массив `{starts_at,ends_at,reason}` |
| `POST /api/schedule/events/{event_id}/unavailability/{mark_id}/accept/` или `/reject/` | organizer | Рассмотреть отметку |
| `POST /api/schedule/events/{event_id}/build/` | organizer | Построить расписание; необязательно `{mode,seed,new_seed}` |
| `PUT /api/schedule/events/{event_id}/assignments/{event_team_id}/` | organizer | Назначить слот: `{slot_id,is_pinned}` |
| `POST /api/schedule/events/{event_id}/swap/` | organizer | Обменять команды: `{a,b}` (ID event-team назначений) |
| `POST /api/schedule/events/{event_id}/sections/{section_id}/add-slots/` | organizer | Добавить слоты: `{count}` |
| `POST /api/schedule/events/{event_id}/publish/` | organizer | Опубликовать готовое расписание |
| `GET /api/schedule/events/{event_id}/export.xlsx` | organizer | Скачать расписание XLSX |
| `GET /api/schedule/my/` | наставник | Расписания команд наставника |
| `GET /api/schedule/my/performances/` | студент или наставник | Опубликованные выступления своих команд |

Создание расписания принимает `slot_minutes`, `changeover_minutes`, `marks_closes_at`. PATCH может включать `sections:[{section_id,break_start,break_minutes}]`. Ответ расписания включает `status`, `version`, `sections`, `slots`, `assignments`, `marks`, `unplaced`, `issues`.

Изменения расписания возвращают `ETag: "<version>"`. Frontend должен передавать это значение в `If-Match` на следующем изменении; при конфликте версии backend отвечает `409 stale_version`. Сейчас проверка на сервере выполняется, если заголовок `If-Match` передан.

## 6. Общий формат ошибок

Доменные и DRF ошибки:

```json
{
  "error": {
    "code":"event_not_ready",
    "message":"Нельзя открыть приём оценок: устраните причины готовности.",
    "details":{"reasons":[{"code":"teams_without_section","count":2}]}
  }
}
```

Frontend должен ветвиться по `error.code`, показывать `error.message`, а поля ошибок читать из `error.details`. Ожидаемые статусы: `400` некорректный запрос, `401` отсутствует/истёк JWT, `403` недостаточно прав, `404` нет объекта, `409` конфликт состояния/версии, `413` файл слишком большой, `415` неподдерживаемый тип файла, `422` данные корректно распознаны, но не проходят бизнес-правило, `429` превышен лимит входа.

## 7. Последовательность запросов для основных экранов

**Эксперт ставит оценку:** `POST /api/auth/login/` → `GET /api/auth/me/` → `GET /api/eval/my/events/` → `GET /api/eval/my/sections/{id}/` → для выбранной команды `GET` и `PUT /api/eval/my/event-teams/{id}/evaluation/`.

**Наставник записывает команду:** `POST /api/auth/login/` → `GET /api/eval/events/{event_id}/teams/` → `POST /api/eval/events/{event_id}/teams/` с `team_id`. Наставник может записывать только команду, связанную с его профилем как «Наставник»; мероприятие должно быть опубликовано, а приём оценок ещё не открыт.

**Студент смотрит участие команды:** `POST /api/auth/login/` → `GET /api/eval/my/team-events/`. Endpoint возвращает опубликованные мероприятия команд, где студент связан как «Студент». Итог предзащиты/защиты недоступен до закрытия приёма оценок.

**Эксперт регистрируется:** `POST /api/auth/login/` → `POST /api/eval/events/{event_id}/expert-registration/` → `GET /api/eval/my/expert-registrations/`. За сутки до мероприятия Celery переводит заявку в `awaiting_confirmation` и отправляет письмо; эксперт подтверждает или отклоняет заявку соответствующим POST endpoint. Организатор смотрит заявки и статусы через `/api/eval/events/{event_id}/expert-registrations/` и распределяет экспертов по аудиториям существующим endpoint-ом.

Для локальной разработки используется `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend`: сообщение выводится в лог worker. Для доставки писем нужно задать SMTP параметры `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` или `EMAIL_USE_SSL` и `DEFAULT_FROM_EMAIL` в Docker environment.

Статусы регистрации: `registered` (записался), `awaiting_confirmation` (отправлен email-запрос), `confirmed`, `declined`. Организатор может назначить аудиторию зарегистрированному эксперту до его подтверждения; новый эксперт без регистрации отклоняется с `expert_not_registered`.

**Организатор создаёт предзащиту:** создать шаблон → `POST /api/events/` с объектом `evaluation` → опубликовать мероприятие → создать аудитории → наставники регистрируют команды, эксперты подают заявки → организатор назначает зарегистрированных экспертов и распределяет команды → `POST .../open/` → эксперты сохраняют оценки → `POST .../close/` → `POST .../results/publish/` → все авторизованные пользователи читают `GET .../public-results/`.

**Организатор публикует расписание:** настроить допуск и список команд → создать расписание и сетки аудиторий → опубликовать мероприятие → открыть сбор → наставники сохраняют отметки → построить расписание → устранить `unplaced`/`issues` ручными назначениями или перестроением → опубликовать расписание.

## 8. Новые пользовательские сценарии

Текущий контракт включает следующие сценарии:

- наставник записывает только связанную с ним команду на опубликованную предзащиту/защиту до открытия оценивания;
- студент получает опубликованные мероприятия своих команд через `/api/eval/my/team-events/`, результаты доступны после закрытия оценивания;
- публичные результаты доступны через `/api/eval/events/{event_id}/public-results/` после явной публикации организатором;
- импорт проектов выполнен локально командой `import_query_projects`; импорт не обращается к API ТПУ;
- вход и профили остаются локальными; интеграция с API ТПУ не планируется.

Подготовка защиты использует `GET /api/eval/events/{id}/passed-teams/`; публичные итоги публикуются отдельно и не содержат комментариев экспертов. Результаты не отправляются во внешнюю систему и не изменяют legacy-очки рейтинга.

## 9. Локальная проверка

### Запустить backend

```bash
docker compose -f docker/docker-compose.yml up --build -d
docker compose -f docker/docker-compose.yml ps
```

Дождитесь статусов `healthy` у `web`, `db` и `redis`; worker и beat должны быть `Up`. Откройте Swagger UI по адресу выше. Корневой URL `/` намеренно не является frontend-страницей.

### Запустить автоматические API-сценарии

```bash
docker compose -f docker/docker-compose.yml --profile test run --build --rm test
```

Django создаёт отдельную временную БД, выполняет миграции и удаляет её после завершения. Тесты лежат централизованно в корневой папке `tests/` и сгруппированы по функциональным областям.

### Создать локального организатора

Если в базе ещё нет администратора:

```bash
docker compose -f docker/docker-compose.yml exec web python manage.py createsuperuser
```

Superuser получает права organizer. Получите JWT:

```bash
curl -X POST http://localhost:8000/api/auth/login/ \
  -H 'Content-Type: application/json' \
  -d '{"username":"<username>","password":"<password>"}'
```

Подставляйте возвращённый `access` в последующие запросы:

```bash
curl http://localhost:8000/api/auth/me/ \
  -H 'Authorization: Bearer <access>'
```

### Проверить роли и сценарии

1. Создайте тестового эксперта через `POST /api/events/invitations/`, примите приглашение через `/api/events/auth/invitations/accept/`, затем войдите под ним и проверьте `/api/eval/my/events/`.
2. Убедитесь, что в локальной БД есть проекты/команды: `GET /api/teams/`. Если список пуст, сначала нужны синхронизированные или тестовые записи команд; без них нельзя пройти оценивание и расписание end-to-end.
3. От имени organizer создайте шаблон, предзащиту и аудитории; добавьте существующие `team_id`, назначьте эксперта и откройте приём. Проверьте ошибку `event_not_ready`, если не назначен эксперт или команда не распределена.
4. От имени эксперта проверьте список своих аудиторий, сохранение черновика и отправку полной оценки; запрос с неполным `scores` должен вернуть `incomplete_evaluation`.
5. Закройте предзащиту, проверьте `/passed-teams/`, затем создайте защиту из выбранных прошедших команд.
6. Для расписания используйте команду с существующей связью наставника в `Student_Teams`. Настройте расписание, откройте сбор, сохраните отметку наставника, постройте и опубликуйте расписание; проверьте `/api/schedule/my/performances/` от имени студента команды.
7. Проверьте ограничения прав: студент не может создавать мероприятие, эксперт не видит чужую аудиторию, наставник не редактирует расписание.

Для быстрой проверки отдельных HTTP-запросов используйте Swagger UI или Postman. Для полноценной приёмки нужны тестовые пользователи разных ролей, существующие записи команд и связки наставников; создание только superuser не заполняет эти бизнес-данные.

## 10. Известные ограничения документации

Swagger UI/OpenAPI JSON доступны, однако генератор `drf-spectacular` сейчас не может вывести request/response-схемы для ряда новых `APIView`; при построении схемы пишет предупреждения `unable to guess serializer`. Этот документ фиксирует маршруты и известные payloads для frontend, но OpenAPI JSON пока нельзя считать полным машинным контрактом. Отдельно нужно добавить явные схемы сериализаторов для непокрытых APIView и сверить их с этим документом.

Автотесты покрывают основные интеграционные сценарии, но пока не все endpoint-ы и граничные условия. Ручной чек-лист выше дополняет их и не считается автоматически пройденным.
