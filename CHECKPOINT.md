# SA checkpoint — upload fixes in progress

The isolated Chrome/MySQL retry saved 87 SYBA, 89 SYBCom and 60 SYCS enrollments. Comparison with the printed timetable and semester catalog identified 14 examinations across three dates. The corrected import separated both SYBA VSC papers and all three SYBCom co-curricular alternatives. Each upload reported zero rejected rows. On 24 October Chrome saved one exclusion, generated and previewed 235 placements, published the arrangement and retrieved the one-page PDF as Teacher. Fourteen timetable regression tests passed.

- The development environment uses Poppler's `pdftoppm.exe` and its matching DLLs in `.venv/poppler/bin`. On another installation, provision trusted Poppler binaries and set `SA_PDFTOPPM` to the absolute executable path if needed. Also verify Windows OCR under the Django service identity.
- Live academic setup lacked SYBA and SYBCom. Confirm and register their correct department and stream before retrying. Preserve separate BSc and CS classes.
- Forty SYCS roll numbers conflict with names from a withdrawn sample roster. All 40 sample enrollments are inactive, have no retained supporting PDF and have no seat placements. The class/year/roll uniqueness constraint still reserves those identifiers. Any cleanup requires separate approval and a check of other historical references.
- After the source records are resolved, verify retry warnings, candidate counts, exclusions, generation, publication and download for the affected timetable. No live repair has been applied.
- Machine-specific tunnel settings and private verification files remain local.
