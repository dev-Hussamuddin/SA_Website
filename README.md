# SA · College Examination Seating Arrangement System

SA is a Django 5.2 project for Python 3.13 and MySQL. Phase 1 establishes the project foundation. The approved 32-page V4 design is the official UI reference.

## Local setup

From the SA workspace in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
.\.venv\Scripts\python.exe -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Copy the example only if `.env` does not already exist. Edit the local `.env` file. Paste the generated value into `SA_SECRET_KEY` and enter the MySQL credentials in `SA_DB_USER` and `SA_DB_PASSWORD`. Keep these values private. For passwords containing spaces or special characters, use dotenv quoting. An existing process environment variable takes precedence over the matching `.env` entry.

The database defaults to `sa_db` at `127.0.0.1:3306`. A running MySQL instance, a dedicated SA database, and a database account with access to that database are required. The connectivity check is read-only.

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py shell -c "from django.db import connection; cursor = connection.cursor(); cursor.execute('SELECT 1'); print(cursor.fetchone()[0]); cursor.close()"
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000/ and select your role. The existing SA database already has the Phase 2 schema. Its application account has data access only.

## First Creator and authentication

From a trusted interactive local terminal, run `.\.venv\Scripts\python.exe manage.py create_initial_creator`. Enter a unique User ID and type the password twice at the hidden prompts. The command checks the configured password policy and serializes first-Creator provisioning on MySQL. It refuses to create another Creator. The website lets a Creator manage Admins and Teachers and lets an Admin manage Teachers.

For production, install `requirements-production.txt`, use `config.production` as the Django settings module, serve static files, terminate HTTPS at the deployment edge, and set explicit allowed hosts. Set `SA_REDIS_URL` privately to a protected Redis service shared by all application workers. Use HTTPS to Django or configure a trusted proxy to communicate HTTPS status. Untrusted clients must not be able to supply the proxy's scheme header. The development profile uses a process-local rate-limit cache. Both profiles bound sign-in attempts per normalized User ID and direct peer IP in five-minute windows. Production uses secure cookies, HTTPS redirection and HSTS. Use Django's deployment check with the actual deployment settings.

## Student and academic data management

Sign in as Admin and open **Student management**. Use **Academic setup** to register the academic year, departments, streams and FY/SY/TY classes. Use **Add student** for a mid-year admission or **Upload annual student data** to import one or more PDFs.

PDF text extraction uses pypdf. Image-only roster pages use the local Windows PDF renderer and Windows OCR with the installed user-profile recognition languages. Scanning runs during the upload request. Upload up to ten files, totaling up to 30 MB, with at most 100 pages per file. Private source PDFs are kept under the ignored `media/student-imports/` directory. Include this directory in private backups and keep it outside public static-file hosting.

Valid rows save automatically. The import summary reports duplicates and failures. Upload a corrected source to retry. Removing a student withdraws that annual enrollment from the active roster and future exam candidate lists while preserving its history and published arrangements.

## Approved requirements for the seating allocation algorithm

1. Use a standard batch (block) size of 30 students.
2. Cap every batch at 35 students, including exceptional cases.
3. Only a remainder of 1–5 students may be added to an existing batch of 30, subject to physical capacity and class limits.
4. For a remainder of six or more, start a separate batch. For example, 66 students require a separate batch for the six remaining after two batches of 30.
5. On the initial pass, place at most two batches in each suitable classroom.
6. After two batches, move to the next suitable classroom even if seats remain vacant.
7. Revisit vacant seats and introduce a third batch only as a last resort after all suitable classrooms have been utilized. A fourth simultaneous block is prohibited. Record every remaining candidate as unallocated for Admin resolution.
8. Physical capacity is a hard limit. Allocate one student per bench. Room 106 is ineligible for both automatic and manual allocation.
9. Allow at most two distinct academic classes per classroom. Several blocks can belong to one class, and a block may contain more than one class or subject within the room limit.
10. Generate for the selected date. Papers sharing a room must start together. Reuse the room only after its last occupying exam ends. Include scheduled class members by default, honor exam-specific exclusions without reserving seats, and retain original rolls. Preserve continuous day-wide block numbering, one teacher per block, same-floor preference, historical shuffling support, and explicit unallocated records for Admin resolution.
11. Minimizing vacant seats is not a primary objective. Room-use preferences must respect the initial two-batch pass.
12. Keep allocation settings and decision rules modular so approved teacher feedback can be incorporated without rewriting the allocator.

The 35-student cap supersedes the earlier 36-student exception and its examples for future allocation. Historical snapshots retain their recorded values. The engine enforces the current limits on new drafts. On the initial pass it compares usable seats under the two-block limit, then applies floor and shuffling preferences and prefers a closer capacity fit.

## Examination timetable management

Admins can register subjects and their classes in **Student management → Academic setup → Subjects**. Open **Exam timetable**, choose the academic year and upload one or more private PDFs. Both import pages accept up to ten files totaling 30 MB. The student importer can detect a printed, registered academic year. Select a year explicitly when the document does not identify it. SA validates and saves complete papers, then shows an import summary. Ruled scans use Poppler (pdftoppm on PATH), Windows OCR and local line recognition. PDF files stay in the private media directory. Scanned pages use the Windows OCR prerequisites described above.

**Generate SA** shows every confirmed paper for the selected date and its current appearing count. Under **Continue to exclusions**, choose the class and paper, enter the complete comma-separated exclusion list and save. Saving an empty list restores the paper's excluded students. Switching dates starts a fresh selection. Red messages identify unresolved source records for the selected date. Use the file-specific retry link in the original import summary to replace a failed document. Class registration alone provides no evidence of an exam.

For a date with an arrangement, **Delete current arrangement → Confirm deletion** records an Admin withdrawal. Previous publications remain in Admin history. Teacher access resumes only after a fresh arrangement is explicitly published. The generation and preview interfaces will connect to the existing revision and publication services during their approved phases.

To test manually with isolated sample records, run this from the SA workspace:

```powershell
.\.venv\Scripts\python.exe -m tests.timetable_demo
```

The demo uses a temporary SQLite database, private upload directory, and a local Admin password you enter at the prompt. Open the loopback URL printed by the command. Upload `multi-date.pdf` from the printed folder. After import, compare 29 October 2026 (FYBA and FYCS) with 30 October (FYBA only). Exclude roll `001` from one paper, then compare the other paper's appearing count. The demo also supplies scanned and hybrid samples. Stop with Ctrl+C and restart for an empty demo database.

### Approved timetable and Generate SA requirements

During the timetable phase, extract examination dates, classes, subjects, and start and end times from text, scanned, and hybrid PDFs. One PDF, page, or table can contain multiple dates. Support merged date cells, multiple tables per page, and tables spanning pages. Carry a date across the rows it covers. Report incomplete records in the import summary.

During the generation phase, populate the Generate SA date dropdown from confirmed examinations. On each date change, refresh the displayed examinations, subjects, timings, and distinct Class / Year options. Clear a previous class selection if it is unavailable on the new date. Derive all options from the confirmed timetable and validate submitted selections on the server. Generate separately for the selected date, covering its scheduled papers and timings. Resolve each exclusion against its specific examination and enrollment so it cannot leak to another paper or date.

## Isolated checks without MySQL


```powershell
.\.venv\Scripts\python.exe manage.py check --settings=config.test_settings
.\.venv\Scripts\python.exe manage.py test --settings=config.test_settings
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000 --settings=config.test_settings
```

These commands use an in-memory SQLite database for isolated verification.

For production configuration, verification, and recovery, see the [deployment runbook](deploy/README.md).
