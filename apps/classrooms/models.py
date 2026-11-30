from django.db import models


class Classroom(models.Model):
    number = models.CharField(max_length=32, unique=True)
    floor = models.CharField(max_length=50)
    capacity = models.PositiveIntegerField()
    available = models.BooleanField(default=True)

    def can_allocate(self):
        return self.available and self.number.strip() != "106" and self.capacity > 0
