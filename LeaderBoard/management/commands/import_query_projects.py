import hashlib
import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.core.validators import URLValidator
from django.db import transaction

from LeaderBoard.models import Projects, Student_Teams, Students, Teams


MANAGER_RE = re.compile(r"^\s*(?P<name>.+?)\s*\((?P<group>[^()]*)\)\s*\|\s*(?P<id>\d+)\s*$")
STUDENT_RE = re.compile(r"^\s*(?P<name>.+?)\s*\((?P<group>[^()]*)\)\s*-\s*(?P<stack>.+?)\s*$")
STUDENT_DELIMITER_RE = re.compile(r",\s*(?=[^,()]+\s+\([^()]+\)\s*-\s*)")


@dataclass(frozen=True)
class Person:
    full_name: str
    student_group: str
    role: str
    stack: str = ""
    someone_id: str = ""


@dataclass
class ImportRow:
    row_number: int
    title: str
    url: str
    people: list[Person]
    warnings: list[str] = field(default_factory=list)


def normalize(value):
    return " ".join((value or "").casefold().replace("ё", "е").split())


def name_parts(full_name):
    parts = full_name.split()
    if len(parts) < 2:
        raise ValueError(f"Не удалось разделить ФИО на имя и фамилию: {full_name!r}")
    # В файле имя идёт перед фамилией: «Имя Фамилия».
    return parts[0], parts[-1], " ".join(parts[1:-1])


def parse_manager(value):
    match = MANAGER_RE.fullmatch(value or "")
    if not match:
        raise ValueError("manager должен иметь формат «Имя Фамилия (группа) | ID»")
    name_parts(match.group("name"))
    return Person(
        full_name=match.group("name").strip(),
        student_group=match.group("group").strip(),
        role="Наставник",
        someone_id=match.group("id"),
    )


def parse_students(value):
    if not value or not value.strip():
        return []
    result = []
    for token in STUDENT_DELIMITER_RE.split(value.strip()):
        match = STUDENT_RE.fullmatch(token)
        if not match:
            raise ValueError(f"Не удалось разобрать студента: {token!r}")
        name_parts(match.group("name"))
        result.append(Person(
            full_name=match.group("name").strip(),
            student_group=match.group("group").strip(),
            role="Студент",
            stack=match.group("stack").strip(),
        ))
    return result


def load_rows(path):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise CommandError("Для чтения XLSX установите зависимости проекта (openpyxl).") from exc

    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    header_cells = next(sheet.iter_rows(min_row=1, max_row=1), ())
    headers = [str(cell.value or "").strip().casefold() for cell in header_cells]
    required = ("title", "url", "manager", "students")
    if len(set(headers)) != len(headers) or not set(required).issubset(headers):
        raise CommandError(f"Ожидались уникальные столбцы {required}; найдены {headers}.")
    index = {name: headers.index(name) for name in required}
    validate_url = URLValidator(schemes=("http", "https"))
    rows = []
    for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        title = str(values[index["title"]] or "").strip()
        url = str(values[index["url"]] or "").strip()
        manager_value = str(values[index["manager"]] or "").strip()
        students_value = str(values[index["students"]] or "").strip()
        if not any((title, url, manager_value, students_value)):
            continue
        if not title:
            raise CommandError(f"Строка {row_number}: не заполнен title.")
        if len(title) > 200:
            raise CommandError(f"Строка {row_number}: title длиннее 200 символов.")
        if url:
            try:
                validate_url(url)
            except Exception as exc:
                raise CommandError(f"Строка {row_number}: некорректный url {url!r}.") from exc
        try:
            manager = parse_manager(manager_value)
            students = parse_students(students_value)
        except ValueError as exc:
            raise CommandError(f"Строка {row_number}: {exc}") from exc
        warnings = []
        duplicate_manager = next(
            (person for person in students if normalize(person.full_name) == normalize(manager.full_name)),
            None,
        )
        if duplicate_manager:
            manager = Person(
                full_name=manager.full_name,
                student_group=manager.student_group,
                role=manager.role,
                stack=duplicate_manager.stack,
                someone_id=manager.someone_id,
            )
            students = [person for person in students if person is not duplicate_manager]
            warnings.append(
                f"Строка {row_number}: менеджер также указан среди студентов; записан один раз как наставник."
            )
        rows.append(ImportRow(row_number, title, url, [manager, *students], warnings))
    workbook.close()
    if not rows:
        raise CommandError("В файле не найдено строк для импорта.")
    return rows


def build_student_index():
    by_name = defaultdict(list)
    by_id = {}
    for student in Students.objects.only(
        "login", "someone_id", "first_name", "last_name", "patronymic", "student_group",
        "is_imported_placeholder",
    ).iterator(chunk_size=2000):
        if not student.is_imported_placeholder:
            key = (
                normalize(student.first_name),
                normalize(student.last_name),
                normalize(student.student_group),
            )
            by_name[key].append(student)
        if student.someone_id:
            by_id[str(student.someone_id).strip()] = student
    return by_name, by_id


def find_person(person, by_name, by_id, team=None):
    if person.role == "Наставник":
        student = by_id.get(person.someone_id)
        return student, "" if student else f"в Students отсутствует someone_id={person.someone_id}"
    first_name, last_name, _ = name_parts(person.full_name)
    key = (normalize(first_name), normalize(last_name), normalize(person.student_group))
    candidates = by_name.get(key, [])
    if len(candidates) == 1:
        return candidates[0], ""
    if team:
        imported = Students.objects.filter(login=placeholder_login(person, team)).first()
        if imported:
            return imported, ""
    if len(candidates) > 1:
        return None, f"неоднозначное совпадение: {person.full_name} ({person.student_group})"
    return None, f"в Students не найдены ФИО и группа: {person.full_name} ({person.student_group})"


def placeholder_login(person, team):
    if person.role == "Наставник":
        identity = f"mentor:{person.someone_id}"
    else:
        identity = f"student:{team.pk}:{normalize(person.full_name)}:{normalize(person.student_group)}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:40]
    return f"imported-{digest}"


def get_or_create_placeholder(person, team):
    first_name, last_name, patronymic = name_parts(person.full_name)
    student, created = Students.objects.get_or_create(
        login=placeholder_login(person, team),
        defaults={
            "someone_id": person.someone_id or None,
            "first_name": first_name,
            "last_name": last_name,
            "patronymic": patronymic or None,
            "student_group": person.student_group or None,
            "direction_name": None,
            "faculty": None,
            "study_year": None,
            "study_score": None,
            "debt_count": None,
            "top_view": None,
            "user": None,
            "is_imported_placeholder": True,
        },
    )
    return student, created


def find_project(title, url):
    if url:
        by_url = list(Projects.objects.filter(url=url)[:2])
        if len(by_url) > 1:
            return None, "", "несколько Projects с одинаковым url"
        if by_url:
            return by_url[0], "update", ""
    by_title = list(Projects.objects.filter(project_name=title)[:2])
    compatible = [project for project in by_title if not project.url or project.url == url]
    if len(compatible) == 1:
        return compatible[0], "update", ""
    if len(compatible) > 1:
        return None, "", "несколько Projects с одинаковым title и совместимым url"
    if not url and by_title:
        return None, "", "несколько Projects с одинаковым title без url для сопоставления"
    return None, "create", ""


def validate_source_projects(rows):
    urls = {}
    errors = []
    for row in rows:
        normalized_title = normalize(row.title)
        if row.url:
            previous_title = urls.get(row.url)
            if previous_title and normalize(previous_title) != normalized_title:
                errors.append(f"строка {row.row_number}: url {row.url!r} указан для разных title")
            urls[row.url] = row.title
    if errors:
        raise CommandError("В XLSX есть конфликтующие проекты:\n- " + "\n- ".join(errors))


class Command(BaseCommand):
    help = "Импортирует проекты и связи участников из Query.xlsx. Без --commit выполняет только проверку."

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="Путь к XLSX внутри контейнера.")
        parser.add_argument("--commit", action="store_true", help="Записать изменения в БД.")
        parser.add_argument("--report", help="Записать CSV-отчёт о создаваемых placeholder-записях.")

    def handle(self, *args, **options):
        path = Path(options["file"])
        if not path.is_file():
            raise CommandError(f"Файл не найден: {path}")
        rows = load_rows(path)
        validate_source_projects(rows)
        for warning in (warning for row in rows for warning in row.warnings):
            self.stdout.write(self.style.WARNING(warning))
        by_name, by_id = build_student_index()
        ambiguities = []
        project_plans = {}
        placeholder_keys = set()
        placeholder_records = {}
        matched_links = set()
        team_count = 0

        for row in rows:
            project, action, error = find_project(row.title, row.url)
            if error:
                ambiguities.append(f"строка {row.row_number}: проект «{row.title}»: {error}")
                continue
            key = project.pk if project else (row.url if row.url else normalize(row.title))
            if key not in project_plans:
                teams = list(Teams.objects.filter(project=project)[:2]) if project else []
                if len(teams) > 1:
                    ambiguities.append(f"строка {row.row_number}: у проекта «{row.title}» несколько команд")
                    continue
                project_plans[key] = {
                    "action": action,
                    "team_exists": bool(teams),
                    "team": teams[0] if teams else None,
                    "people": set(),
                }
                if not teams:
                    team_count += 1
            plan = project_plans[key]
            for person in row.people:
                student, error = find_person(person, by_name, by_id, plan["team"])
                if not student:
                    placeholder_key = (
                        ("mentor", person.someone_id) if person.role == "Наставник"
                        else ("student", key, normalize(person.full_name), normalize(person.student_group))
                    )
                    placeholder_keys.add(placeholder_key)
                    placeholder_records.setdefault(placeholder_key, (row.row_number, person))
                    plan["people"].add((placeholder_key, person.role, person.stack))
                    if error.startswith("неоднозначное"):
                        self.stdout.write(self.style.WARNING(
                            f"Строка {row.row_number}: {error}; будет создан отдельный placeholder."
                        ))
                else:
                    person_key = (student.pk, person.role, person.stack)
                    plan["people"].add(person_key)
                    matched_links.add((key, student.pk, person.role))

        if ambiguities:
            raise CommandError("Импорт остановлен из-за неоднозначных данных:\n- " + "\n- ".join(sorted(set(ambiguities))))
        self.stdout.write(f"Строк проектов: {len(rows)}; уникальных проектов: {len(project_plans)}; новых команд: {team_count}.")
        placeholder_by_role = defaultdict(int)
        for placeholder_key in placeholder_keys:
            placeholder_by_role[placeholder_key[0]] += 1
        self.stdout.write(
            f"Уже найдено связей: {len(matched_links)}; будет создано placeholders: {len(placeholder_keys)} "
            f"(наставников {placeholder_by_role['mentor']}, студентов {placeholder_by_role['student']})."
        )
        if options["report"]:
            report_path = Path(options["report"])
            with report_path.open("w", encoding="utf-8-sig", newline="") as report_file:
                writer = csv.writer(report_file)
                writer.writerow(["row", "role", "full_name", "student_group", "someone_id"])
                writer.writerows([
                    [row_number, person.role, person.full_name, person.student_group, person.someone_id]
                    for _, (row_number, person) in sorted(placeholder_records.items(), key=lambda item: repr(item[0]))
                ])
            self.stdout.write(f"Отчёт placeholders записан: {report_path}")
        if not options["commit"]:
            self.stdout.write(self.style.WARNING("Проверочный режим: изменений в БД нет. Для записи используйте --commit."))
            return

        with transaction.atomic():
            for row in rows:
                project, action, error = find_project(row.title, row.url)
                if error:
                    raise CommandError(f"Строка {row.row_number}: {error}")
                if project is None:
                    project = Projects.objects.create(project_name=row.title, url=row.url or None)
                else:
                    updates = []
                    if project.project_name != row.title:
                        project.project_name = row.title
                        updates.append("project_name")
                    if row.url and project.url != row.url:
                        project.url = row.url
                        updates.append("url")
                    if updates:
                        project.save(update_fields=updates)
                team, created = Teams.objects.get_or_create(project=project)
                for person in row.people:
                    student, error = find_person(person, by_name, by_id, team)
                    if not student:
                        student, _ = get_or_create_placeholder(person, team)
                    elif not student.is_imported_placeholder:
                        old_placeholder = Students.objects.filter(
                            login=placeholder_login(person, team),
                            is_imported_placeholder=True,
                        ).first()
                        if old_placeholder:
                            Student_Teams.objects.filter(team=team, student=old_placeholder).delete()
                    Student_Teams.objects.update_or_create(
                        team=team,
                        student=student,
                        defaults={"rol": person.role, "stack": person.stack or None},
                    )
        self.stdout.write(self.style.SUCCESS(
            f"Импорт завершён: обработано {len(rows)} строк проектов; создано/обновлено связей участников {sum(len(plan['people']) for plan in project_plans.values())}."
        ))
