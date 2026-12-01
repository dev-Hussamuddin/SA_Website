import hashlib
from pathlib import Path
from uuid import uuid4

import logging
import re
from pypdf import PdfReader
from django.core.exceptions import ValidationError
from django.conf import settings
from django.db import transaction

from .models import ImportBatch, ImportFile, ImportRow


def stage_pdfs(actor, year, files, *, kind, scan, require_printed_year=False):
    actor.require_admin()
    directory = Path(settings.MEDIA_ROOT) / {"students": "student-imports", "timetable": "timetable-imports"}[kind]
    directory.mkdir(parents=True, exist_ok=True)
    saved, scanned = [], []
    try:
        for upload in files:
            path = directory / f"{uuid4().hex}.pdf"
            digest = hashlib.sha256()
            with path.open("xb") as output:
                saved.append(path)
                for chunk in upload.chunks():
                    output.write(chunk)
                    digest.update(chunk)
            previous=ImportFile.objects.filter(withdrawn_at__isnull=True,sha256=digest.hexdigest(),batch__kind=kind,
                batch__academic_year=year,batch__status="confirmed").order_by("-pk").first()
            # Timetable interpretation also depends on the currently available semester catalogs.
            if previous and kind=="students" and not require_printed_year and not previous.importrow_set.exclude(extracted__has_key="curriculum").exists() and not previous.importrow_set.exclude(status="verified").exclude(errors=["Duplicate"]).exists():
                mode=previous.format
                records=list(previous.importrow_set.order_by("pk").values_list("page","extracted"))
            else:
                try:
                    with path.open("rb") as source:
                        if source.read(5)!=b"%PDF-":
                            raise ValidationError("Choose a PDF document.")
                    mode, records = scan(path)
                    if kind=="students":
                        labels=printed_years(path)
                        if require_printed_year and not labels:
                            raise ValidationError("The academic year is unreadable. Retry this file with its academic year selected.")
                        if labels and (len(labels)!=1 or normalized_year(year.label) not in labels):
                            raise ValidationError("The printed academic year does not match the selected year.")
                except Exception as exc:
                    if not isinstance(exc,ValidationError):
                        logging.getLogger(__name__).warning("Local PDF extraction failed (%s)",type(exc).__name__)
                    detail=" ".join(exc.messages) if isinstance(exc,ValidationError) else "Retry with a clearer or corrected PDF."
                    mode,records="unknown",[(1,{"file_error":"Unable to extract data from the uploaded PDF. "+detail})]
            if not records:
                records=[(1,{"raw":"No rows identified."})]
            scanned.append((path, upload.name, digest.hexdigest(), mode, records))
        with transaction.atomic():
            batch = ImportBatch.objects.create(kind=kind, academic_year=year, uploaded_by=actor, status="review")
            for path, name, digest, mode, records in scanned:
                file = ImportFile.objects.create(batch=batch, original_name=name, sha256=digest, format=mode,
                    storage_key=path.relative_to(settings.MEDIA_ROOT).as_posix())
                ImportRow.objects.bulk_create([ImportRow(file=file, page=page, extracted=row) for page, row in records])
            from .automatic import finish
            finish(batch,actor)
            batch.refresh_from_db()
            return batch
    except Exception:
        for path in saved:
            path.unlink(missing_ok=True)
        raise

_YEAR=re.compile(r"(?<!\d)(20\d{2})\s*[-\u2013\u2014/]\s*(20\d{2}|\d{2})(?!\d)")


def normalized_year(text):
    match=_YEAR.search(text)
    if match:
        start,end=match.groups()
        if int(end[-2:])==(int(start)+1)%100:
            return start+"-"+str(int(start)+1)


def printed_years(source):
    pdf=PdfReader(source)
    if pdf.is_encrypted or not 1<=len(pdf.pages)<=100:
        return set()
    result=set()
    for page in pdf.pages:
        for match in _YEAR.finditer(page.extract_text() or ""):
            value=normalized_year(match[0])
            if value:
                result.add(value)
    if not result and not (pdf.pages[0].extract_text() or "").strip():
        from tempfile import TemporaryDirectory
        from apps.students.scanning import ocr_text
        with TemporaryDirectory() as temporary:
            if isinstance(source, Path):
                path=source
            else:
                path=Path(temporary)/"year.pdf"
                source.seek(0)
                with path.open("wb") as output:
                    for chunk in source.chunks():
                        output.write(chunk)
            for match in _YEAR.finditer(ocr_text(path,1)):
                if value:=normalized_year(match[0]):
                    result.add(value)
    return result


def detect_year(files):
    from apps.students.models import AcademicYear
    labels=set()
    for file in files:
        try:
            if file.read(5)!=b"%PDF-":
                continue
            file.seek(0)
            labels.update(printed_years(file))
        except Exception:
            pass
        finally:
            file.seek(0)
    matches=[year for year in AcademicYear.objects.all() if normalized_year(year.label) in labels]
    if len(labels)!=1 or len(matches)!=1:
        raise ValidationError("Select the academic year. The PDFs do not identify one registered year.")
    return matches[0]
