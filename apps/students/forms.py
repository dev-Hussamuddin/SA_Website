from django import forms

from .models import AcademicYear, ClassGroup, Department, Stream, Subject


class NamedChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return getattr(obj, "label", None) or getattr(obj, "code", None) or obj.name


class StudentForm(forms.Form):
    academic_year = NamedChoice(AcademicYear.objects.order_by("-label"), label="Academic year")
    level = forms.ChoiceField(choices=ClassGroup._meta.get_field("level").choices, label="Year")
    class_group = NamedChoice(ClassGroup.objects.select_related("department", "stream").order_by("code"), label="Department / Stream")
    roll = forms.CharField(max_length=32, label="Roll number")
    name = forms.CharField(max_length=200, label="Student name")

    def clean(self):
        values = super().clean()
        group = values.get("class_group")
        if group and group.level != values.get("level"):
            self.add_error("class_group", "Select a class at the chosen year level.")
        return values


class ClassForm(forms.ModelForm):
    department = NamedChoice(Department.objects.order_by("name"))
    stream = NamedChoice(Stream.objects.order_by("name"))

    class Meta:
        model = ClassGroup
        fields = ["code", "level", "department", "stream"]


class ClassChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return obj.code


class SubjectForm(forms.ModelForm):
    classes = ClassChoices(ClassGroup.objects.order_by("code"), widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Subject
        fields = ["code", "name", "classes"]

    def clean_classes(self):
        classes = self.cleaned_data["classes"]
        if self.instance.pk and self.instance.exam_set.exclude(class_group__in=classes).exists():
            raise forms.ValidationError("Retain classes that already have this subject on a timetable.")
        return classes


class MultipleFiles(forms.ClearableFileInput):
    allow_multiple_selected = True


class PDFs(forms.FileField):
    widget = MultipleFiles

    def __init__(self, **kwargs):
        super().__init__(allow_empty_file=True, **kwargs)

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data]
        clean_file = super().clean
        result = [clean_file(item, initial) for item in files]
        if not result or len(result) > 10 or sum(f.size for f in result) > 30 * 1024 * 1024:
            raise forms.ValidationError("Choose up to 10 PDFs totaling at most 30 MB.")
        if len(result)==1:
            file=result[0]
            signature=file.read(5)
            file.seek(0)
            if signature!=b"%PDF-":
                raise forms.ValidationError("Choose PDF documents only.")
        return result


class UploadForm(forms.Form):
    academic_year = NamedChoice(AcademicYear.objects.order_by("-label"), label="Academic year", required=False, empty_label="Detect from student PDFs")
    files = PDFs(label="Choose PDFs", widget=MultipleFiles(attrs={"accept": "application/pdf,.pdf"}))
