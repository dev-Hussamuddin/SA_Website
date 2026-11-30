from django import forms

from .models import Classroom


class ClassroomForm(forms.ModelForm):
    capacity = forms.RegexField(
        r"^[0-9]+$", label="Benches / chairs", max_length=10,
        widget=forms.TextInput(attrs={"inputmode": "numeric"}),
        error_messages={"invalid": "Enter a positive whole number."},
    )
    available = forms.TypedChoiceField(
        label="Availability", choices=(("True", "Available"), ("False", "Unavailable")),
        coerce=lambda value: value == "True",
    )

    class Meta:
        model = Classroom
        fields = ("number", "floor", "capacity", "available")
        labels = {"number": "Room"}

    def clean_number(self):
        number = self.cleaned_data["number"].upper()
        if number == "106" or self.instance.number == "106":
            raise forms.ValidationError("Room 106 is permanently excluded.")
        if Classroom.objects.exclude(pk=self.instance.pk).filter(number__iexact=number).exists():
            raise forms.ValidationError("This classroom identifier already exists.")
        return number

    def clean_capacity(self):
        value = int(self.cleaned_data["capacity"])
        if not 1 <= value <= 2147483647:
            raise forms.ValidationError("Enter a positive whole number up to 2147483647.")
        return value
