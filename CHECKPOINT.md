# SA checkpoint — upload fixes in progress

Work paused before live remediation. The existing isolated Chrome/MySQL run saved 87 SYBA, 89 SYBCom and 60 SYCS enrollments and 11 examinations across three dates. The summary reported zero rejected rows. The result still needs a paper-by-paper comparison with the source, including possible merged subject titles. The 31 targeted regression tests passed.

- The development environment uses Poppler's `pdftoppm.exe` and its matching DLLs in `.venv/poppler/bin`. On another installation, provision trusted Poppler binaries and set `SA_PDFTOPPM` to the absolute executable path if needed. Also verify Windows OCR under the Django service identity.
- Live academic setup lacked SYBA and SYBCom. Confirm and register their correct department and stream before retrying. Preserve separate BSc and CS classes.
- Forty SYCS roll numbers conflict with names from an earlier sample roster. Check retained sources, withdrawals and historical references before proposing a scoped correction. Removal requires approval.
- After the source records are resolved, verify retry warnings, candidate counts, exclusions, generation, publication and download for the affected timetable. No live repair has been applied.
- Machine-specific tunnel settings and private verification files remain local.
