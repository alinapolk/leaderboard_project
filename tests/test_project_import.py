import pytest
from django.core.management import call_command, CommandError

from LeaderBoard.models import Projects, Student_Teams, Students, Teams
from LeaderBoard.serializers.projects import ProjectsSerializer

pytestmark = pytest.mark.django_db


def create_student(login, someone_id, first_name, last_name, group):
    return Students.objects.create(
        login=login,
        someone_id=someone_id,
        first_name=first_name,
        last_name=last_name,
        student_group=group,
        direction_name="Информационные технологии",
        faculty="Тестовый факультет",
    )


def build_workbook(path, rows):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["title", "url", "manager", "students"])
    for row in rows:
        sheet.append(row)
    workbook.save(path)


def test_import_links_one_manager_to_multiple_projects_and_is_idempotent(tmp_path):
    manager = create_student("manager-login", "270512", "Сергей", "Кукушкин", "8И22")
    first = create_student("student-one", "student-id-1", "Егор", "Вахтаров", "8И52Т")
    second = create_student("student-two", "student-id-2", "Артас", "Иптышев", "8И52Т")
    workbook_path = tmp_path / "projects.xlsx"
    build_workbook(workbook_path, [
        ["Project One", "https://example.test/one", "Сергей Кукушкин (8И22) | 270512",
         "Егор Вахтаров (8И52Т) - Backend"],
        ["Project Two", "https://example.test/two", "Сергей Кукушкин (8И22) | 270512",
         "Артас Иптышев (8И52Т) - Аналитик"],
    ])

    call_command("import_query_projects", file=str(workbook_path), commit=True)
    call_command("import_query_projects", file=str(workbook_path), commit=True)

    assert Projects.objects.count() == 2
    first_project = Projects.objects.get(project_name="Project One")
    assert ProjectsSerializer(first_project).data["url"] == "https://example.test/one"
    assert Teams.objects.count() == 2
    manager_links = Student_Teams.objects.filter(student=manager, rol="Наставник")
    assert manager_links.count() == 2
    assert {link.team.project.url for link in manager_links} == {
        "https://example.test/one", "https://example.test/two",
    }
    assert Student_Teams.objects.get(student=first).rol == "Студент"
    assert Student_Teams.objects.get(student=first).stack == "Backend"
    assert Student_Teams.objects.get(student=second).rol == "Студент"


def test_import_defaults_to_dry_run_and_does_not_create_records(tmp_path):
    create_student("manager-login", "270512", "Сергей", "Кукушкин", "8И22")
    create_student("student-one", "student-id-1", "Егор", "Вахтаров", "8И52Т")
    workbook_path = tmp_path / "projects.xlsx"
    build_workbook(workbook_path, [[
        "Preview Project", "https://example.test/preview", "Сергей Кукушкин (8И22) | 270512",
        "Егор Вахтаров (8И52Т) - Backend",
    ]])

    call_command("import_query_projects", file=str(workbook_path))

    assert not Projects.objects.exists()
    assert not Teams.objects.exists()
    assert not Student_Teams.objects.exists()


def test_import_creates_placeholder_profiles_with_null_missing_fields(tmp_path):
    workbook_path = tmp_path / "projects.xlsx"
    build_workbook(workbook_path, [[
        "Placeholder Project", "https://example.test/blocked", "Сергей Кукушкин (8И22) | 270512",
        "Неизвестный Студент () - Backend",
    ]])

    call_command("import_query_projects", file=str(workbook_path), commit=True)
    call_command("import_query_projects", file=str(workbook_path), commit=True)

    manager = Students.objects.get(someone_id="270512")
    student_link = Student_Teams.objects.get(rol="Студент")
    student = student_link.student
    assert manager.is_imported_placeholder is True
    assert manager.login.startswith("imported-")
    assert manager.direction_name is None
    assert manager.faculty is None
    assert student.is_imported_placeholder is True
    assert student.someone_id is None
    assert student.student_group is None
    assert student.direction_name is None
    assert student.faculty is None
    assert student_link.stack == "Backend"
    assert student_link.team.project.project_name == "Placeholder Project"
    assert Students.objects.filter(is_imported_placeholder=True).count() == 2
    assert Student_Teams.objects.count() == 2

    student.history_work_all = 25
    student.save(update_fields=["history_work_all"])
    from LeaderBoard.selectors.leaderboard import get_leaderboard_students
    from LeaderBoard.services.rating_service import recalculate_all_ratings

    assert student.login not in get_leaderboard_students().values_list("login", flat=True)
    recalculate_all_ratings()
    student.refresh_from_db()
    assert student.rating_score == 0


def test_manager_also_listed_as_student_is_stored_once_as_mentor(tmp_path):
    manager = create_student("manager-login", "270512", "Сергей", "Кукушкин", "8И22")
    workbook_path = tmp_path / "projects.xlsx"
    build_workbook(workbook_path, [[
        "Dual Role Project", "https://example.test/dual", "Сергей Кукушкин (8И22) | 270512",
        "Сергей Кукушкин (8И22) - Backend",
    ]])

    call_command("import_query_projects", file=str(workbook_path), commit=True)

    relation = Student_Teams.objects.get(student=manager)
    assert relation.rol == "Наставник"
    assert relation.stack == "Backend"
    assert Student_Teams.objects.count() == 1


def test_import_allows_same_title_when_project_urls_are_distinct(tmp_path):
    workbook_path = tmp_path / "projects.xlsx"
    manager = "Сергей Кукушкин (8И22) | 270512"
    build_workbook(workbook_path, [
        ["Same Project", "https://example.test/one", manager, ""],
        ["Same Project", "https://example.test/two", manager, ""],
    ])

    call_command("import_query_projects", file=str(workbook_path), commit=True)

    assert Projects.objects.count() == 2
    assert set(Projects.objects.values_list("url", flat=True)) == {
        "https://example.test/one", "https://example.test/two",
    }
    assert Teams.objects.count() == 2
    manager = Students.objects.get(someone_id="270512")
    assert manager.is_imported_placeholder is True
    assert Student_Teams.objects.filter(student=manager, rol="Наставник").count() == 2


def test_import_rejects_same_url_for_different_titles(tmp_path):
    workbook_path = tmp_path / "projects.xlsx"
    url = "https://example.test/shared"
    manager = "Сергей Кукушкин (8И22) | 270512"
    build_workbook(workbook_path, [
        ["Project One", url, manager, ""],
        ["Project Two", url, manager, ""],
    ])

    with pytest.raises(CommandError, match="указан для разных title"):
        call_command("import_query_projects", file=str(workbook_path))

    assert not Projects.objects.exists()


def test_reimport_relinks_student_placeholder_when_real_profile_arrives(tmp_path):
    workbook_path = tmp_path / "projects.xlsx"
    build_workbook(workbook_path, [[
        "Reconciliation Project", "https://example.test/reconcile",
        "Сергей Кукушкин (8И22) | 270512", "Егор Вахтаров (8И52Т) - Backend",
    ]])
    call_command("import_query_projects", file=str(workbook_path), commit=True)
    placeholder = Students.objects.get(
        is_imported_placeholder=True,
        first_name="Егор",
        last_name="Вахтаров",
    )
    real_student = create_student("real-egor", "tpu-actual-egor", "Егор", "Вахтаров", "8И52Т")

    call_command("import_query_projects", file=str(workbook_path), commit=True)

    team = Teams.objects.get(project__url="https://example.test/reconcile")
    assert not Student_Teams.objects.filter(team=team, student=placeholder).exists()
    assert Student_Teams.objects.get(team=team, rol="Студент").student == real_student
