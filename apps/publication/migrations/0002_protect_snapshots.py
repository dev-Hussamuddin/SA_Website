from django.db import migrations


def protect_snapshots(apps, schema_editor):
    table = apps.get_model("publication", "Publication")._meta.db_table
    vendor = schema_editor.connection.vendor
    for operation in ("UPDATE", "DELETE"):
        trigger = f"sa_publication_no_{operation.lower()}"
        if vendor == "mysql":
            schema_editor.execute(
                f"CREATE TRIGGER {trigger} BEFORE {operation} ON {table} FOR EACH ROW "
                "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Published snapshots are immutable'"
            )
        elif vendor == "sqlite":
            schema_editor.execute(
                f"CREATE TRIGGER {trigger} BEFORE {operation} ON {table} FOR EACH ROW "
                "BEGIN SELECT RAISE(ABORT, 'Published snapshots are immutable'); END"
            )


def remove_protection(apps, schema_editor):
    for operation in ("update", "delete"):
        schema_editor.execute(f"DROP TRIGGER IF EXISTS sa_publication_no_{operation}")


class Migration(migrations.Migration):
    dependencies = [("publication", "0001_initial")]
    operations = [migrations.RunPython(protect_snapshots, remove_protection, atomic=False)]
