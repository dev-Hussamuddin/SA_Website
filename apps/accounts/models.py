from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.exceptions import PermissionDenied
from django.contrib.auth.password_validation import validate_password
from django.db import models, transaction


class Role(models.TextChoices):
    CREATOR = "creator"
    ADMIN = "admin"
    TEACHER = "teacher"


class AccountManager(BaseUserManager):
    def create_user(self, username, password, *, role):
        if not username or not password or role not in Role.values:
            raise ValueError("Username, password and a valid role are required.")
        user = self.model(username=username, role=role)
        user.set_password(password)
        user.full_clean()
        user.save(using=self._db)
        return user


class Account(AbstractBaseUser):
    username = models.CharField(max_length=150, unique=True)
    role = models.CharField(max_length=8, choices=Role)
    is_active = models.BooleanField(default=True)
    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["role"]
    objects = AccountManager()

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(role__in=Role.values), name="valid_account_role")]

    def can_manage(self, role):
        return self.is_active and (
            self.role == Role.CREATOR and role in (Role.ADMIN, Role.TEACHER)
            or self.role == Role.ADMIN and role == Role.TEACHER
        )

    def require_admin(self):
        if not self.is_active or self.role != Role.ADMIN:
            raise PermissionDenied

    def has_perm(self, perm, obj=None):
        if not self.is_active:
            return False
        app, _, codename = perm.partition(".")
        action, _, model = codename.partition("_")
        if action not in {"view", "add", "change", "delete"}:
            return False
        if app == "accounts":
            return model == "account" and isinstance(obj, Account) and self.can_manage(obj.role)
        if app == "publication":
            if model != "publication" or action in {"change", "delete"}:
                return False
            if self.role == Role.ADMIN:
                return True
            if self.role != Role.TEACHER or action != "view" or obj is None:
                return False
            from apps.publication.models import Publication
            return isinstance(obj, Publication) and obj.pk == Publication.objects.visible(
                self, obj.date
            ).values_list("pk", flat=True).first()
        if app == "students" and model == "studenthistory":
            return self.role == Role.ADMIN and action == "view"
        return self.role == Role.ADMIN and app in {"students", "classrooms", "examinations", "pdf_imports", "seating"}

    def has_perms(self, permissions, obj=None):
        return all(self.has_perm(permission, obj) for permission in permissions)


@transaction.atomic
def manage_account(actor, role, *, username, action, password=None):
    actor = Account.objects.select_for_update().get(pk=actor.pk)
    if not actor.can_manage(role):
        raise PermissionDenied
    if action == "create":
        validate_password(password or "", Account(username=username, role=role))
        return Account.objects.create_user(username, password, role=role)
    target = Account.objects.select_for_update().get(username=username, role=role, is_active=True)
    if action == "remove":
        target.is_active = False
        target.set_unusable_password()
        target.save(update_fields=["is_active", "password"])
    elif action == "password":
        validate_password(password or "", target)
        target.set_password(password)
        target.save(update_fields=["password"])
    else:
        raise ValueError("Unknown account action.")
    return target
