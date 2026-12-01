"""Run the exact upload checks against a private, temporary MySQL instance."""
import contextlib, os, secrets, socket, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from mysql import connector
from django.test import override_settings
os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
import django
django.setup()

binary=Path(os.environ.get("PROGRAMFILES","C:/Program Files"))/"MySQL/MySQL Server 8.0/bin/mysqld.exe"
with tempfile.TemporaryDirectory(prefix="sa-verify-",dir=Path.cwd()/".venv") as temp:
    root=Path(temp);data=root/"data";data.mkdir()
    base=[str(binary),"--no-defaults","--datadir="+str(data),"--log-error="+str(root/"mysql.log")]
    subprocess.run(base+["--initialize-insecure"],check=True,timeout=100)
    password,restricted=secrets.token_hex(25),secrets.token_hex(25)
    init=root/"initialize.sql"
    init.write_text(f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}';\n"
                    "CREATE DATABASE sa_import_verification CHARACTER SET utf8mb4;\n"
                    f"CREATE USER 'sa_verify'@'localhost' IDENTIFIED BY '{restricted}';\n"
                    "GRANT SELECT,INSERT,UPDATE,DELETE ON sa_import_verification.* TO 'sa_verify'@'localhost';\n")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    process=subprocess.Popen(base+["--port="+str(port),"--bind-address=127.0.0.1","--mysqlx=OFF",
        "--skip-log-bin","--local-infile=0","--init-file="+str(init)],creationflags=subprocess.CREATE_NO_WINDOW)
    admin=None
    try:
        for _ in range(100):
            if process.poll() is not None: raise RuntimeError("Temporary server failed to start.")
            try:
                admin=connector.connect(host="127.0.0.1",port=port,user="root",password=password,use_pure=True,connection_timeout=2)
                break
            except connector.Error:
                time.sleep(.4)
        if admin is None: raise RuntimeError("Temporary server unavailable.")
        admin.autocommit=True
        cur=admin.cursor();cur.execute("SELECT @@datadir,VERSION()");directory,version=cur.fetchone()
        assert Path(directory).resolve()==data.resolve()
        init.unlink()
        config=dict(ENGINE="mysql.connector.django",HOST="127.0.0.1",PORT=port,NAME="sa_import_verification",USER="root",PASSWORD=password,
                    OPTIONS={"use_pure":True},TIME_ZONE=None,CONN_HEALTH_CHECKS=False,CONN_MAX_AGE=0,AUTOCOMMIT=True,ATOMIC_REQUESTS=False)
        from django.conf import settings
        from django.db import connections
        from django.core.management import call_command
        config = connections.configure_settings({"default":config})["default"]
        connections.settings["default"]=config
        if hasattr(connections._connections,"default"): del connections["default"]
        from mysql.connector.django.schema import DatabaseSchemaEditor
        from unittest.mock import patch
        def ddl_literal(editor,value):
            editor.connection.ensure_connection()
            conv=editor.connection.connection.converter
            result=conv.quote(conv.escape(conv.to_mysql(value)))
            return bytes(result).decode() if isinstance(result,(bytes,bytearray)) else str(result)
        with patch.object(DatabaseSchemaEditor,"quote_value",ddl_literal):
            call_command("migrate",verbosity=0)
        cur.execute("SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='sa_import_verification'")
        print("Temporary MySQL",version,"triggers",cur.fetchone()[0],flush=True)
        connections.close_all();del connections["default"]
        config.update(USER="sa_verify",PASSWORD=restricted)
        import unittest
        from django.test.utils import setup_test_environment
        setup_test_environment()
        suite=unittest.defaultTestLoader.discover("tests", top_level_dir=".")
        result=unittest.TextTestRunner(verbosity=2).run(suite)
        if not result.wasSuccessful(): raise RuntimeError("Isolated MySQL verification failed")
        from django.db import transaction
        from django.test import Client
        from tests.test_generation import GenerationTests
        from apps.classrooms.models import Classroom
        from apps.seating.generation import generate_day
        from apps.publication.models import publish,Publication
        from apps.publication.report import render_publication
        from apps.seating.views import summary
        with transaction.atomic():
            case=GenerationTests()
            case.client=Client()
            case.setUp()
            case.schedule(466)
            for i in range(8):
                Classroom.objects.create(number=f"R{i}",floor="Second",capacity=60)
            start=time.perf_counter()
            revision=generate_day(case.admin,case.day,case.token())
            generated=time.perf_counter()
            assert summary(revision)["unallocated"]==0
            publication=publish(case.admin,revision)
            published=time.perf_counter()
            output=render_publication(publication)
            assert len(publication.snapshot["placements"])==466
            print(f"466 candidates: preview token + generation {generated-start:.3f}s; summary + publication {published-generated:.3f}s; PDF {time.perf_counter()-published:.3f}s, {len(output)} bytes",flush=True)
            transaction.set_rollback(True)

        from tests.test_workflow import CollegeWorkflowTests
        from apps.pdf_imports.models import ImportFile
        import shutil, hashlib
        workflow=CollegeWorkflowTests()
        workflow.client=Client()
        try:
            workflow.test_import_to_teacher_download()
            original_pdf=render_publication(Publication.objects.get())
            media=Path(settings.MEDIA_ROOT)
            inputs=list(ImportFile.objects.values_list("storage_key","sha256"))
            media_backup=root/"private-media-backup"
            shutil.copytree(media,media_backup)
            restored_media=root/"restored-private-media"
            shutil.copytree(media_backup,restored_media)
            assert inputs and all(hashlib.sha256((restored_media/key).read_bytes()).hexdigest()==digest for key,digest in inputs)
            source="sa_import_verification"
            restore="sa_restore_verification"
            def snapshot(db):
                cur.execute("select table_name from information_schema.tables where table_schema=%s",(db,))
                state={}
                for (table,) in cur.fetchall():
                    cur.execute(f"select * from `{db}`.`{table}` order by 1")
                    state[table]=cur.fetchall()
                cur.execute("select trigger_name,action_timing,event_manipulation,event_object_table,action_statement,definer from information_schema.triggers where trigger_schema=%s order by trigger_name",(db,))
                return state,cur.fetchall()
            def cli(name,args,input=None):
                return subprocess.run([str(binary.with_name(name+".exe")),"--no-defaults","-h127.0.0.1","-P"+str(port),"-uroot",*args],
                    env={**os.environ,"MYSQL_PWD":password},input=input,capture_output=True,check=True).stdout
            dump=cli("mysqldump",["--single-transaction","--no-tablespaces","--set-gtid-purged=OFF","--hex-blob",source])
            cur.execute("create database sa_restore_verification character set utf8mb4")
            cli("mysql",[restore],dump)
            original=snapshot(source)
            assert snapshot(restore)==original and len(original[1])==8
            cur.execute("select table_name,column_name,referenced_table_name,referenced_column_name from information_schema.key_column_usage where table_schema=%s and referenced_table_name is not null",(restore,))
            foreign_keys=cur.fetchall()
            for table,col,parent,ref in foreign_keys:
                cur.execute(f"select 1 from `{restore}`.`{table}` c left join `{restore}`.`{parent}` p on c.`{col}`=p.`{ref}` where c.`{col}` is not null and p.`{ref}` is null limit 1")
                assert not cur.fetchall()
            connections.close_all()
            del connections["default"]
            config.update(NAME=restore,USER="root",PASSWORD=password)
            assert render_publication(Publication.objects.get())==original_pdf
            print(f"Restore verified: {len(original[0])} tables, 8 trigger definitions, {len(foreign_keys)} foreign keys, {len(inputs)} private files, byte-identical published PDF.",flush=True)
        finally:
            workflow.doCleanups()
        connections.close_all()
    finally:
        if admin:
            with contextlib.suppress(connector.Error): admin.cmd_shutdown()
            admin.close()
        try:process.wait(15)
        except subprocess.TimeoutExpired:
            process.terminate();process.wait(15)
