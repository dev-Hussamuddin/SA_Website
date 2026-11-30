from django.db import migrations


# Scalar copies intentionally survive removal or renaming of the source records.
def capture(event, predicate):
    return f"""
        INSERT INTO students_studenthistory
          (enrollment_key, student_key, year_key, academic_year, name, roll,
           class_code, level, department, stream, event)
        SELECT e.id, s.id, y.id, y.label, s.name, e.roll,
               c.code, c.level, d.name, t.name, '{event}'
          FROM students_enrollment e
          JOIN students_student s ON s.id = e.student_id
          JOIN students_academicyear y ON y.id = e.academic_year_id
          JOIN students_classgroup c ON c.id = e.class_group_id
          JOIN students_department d ON d.id = c.department_id
          JOIN students_stream t ON t.id = c.stream_id
         WHERE {predicate}
    """


CAPTURES = {
    "sa_enrolled": ("AFTER INSERT", "students_enrollment", "enrolled", "e.id = NEW.id"),
    "sa_enrollment_edit": ("AFTER UPDATE", "students_enrollment", "updated", "e.id = NEW.id"),
    "sa_enrollment_remove": ("BEFORE DELETE", "students_enrollment", "removed", "e.id = OLD.id"),
    "sa_student_rename": ("AFTER UPDATE", "students_student", "name_changed",
                          "e.student_id = NEW.id AND OLD.name <> NEW.name"),
}


def install(apps, editor):
    mysql = editor.connection.vendor == "mysql"
    editor.execute(capture("baseline", "1=1"))
    for name, (event, table, label, predicate) in CAPTURES.items():
        statement = capture(label, predicate)
        body = statement if mysql else f"BEGIN {statement}; END"
        editor.execute(f"CREATE TRIGGER {name} {event} ON {table} FOR EACH ROW {body}")
    for operation in ("UPDATE", "DELETE"):
        body = ("SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Student history is permanent'"
                if mysql else "BEGIN SELECT RAISE(ABORT, 'Student history is permanent'); END")
        editor.execute(f"CREATE TRIGGER sa_history_no_{operation.lower()} BEFORE {operation} "
                       f"ON students_studenthistory FOR EACH ROW {body}")


class Migration(migrations.Migration):
    dependencies = [("students", "0002_studenthistory")]
    # Removing these protections and the archived rows needs a separate, deliberate migration.
    operations = [migrations.RunPython(install, atomic=False)]
