import django
from django.db import models
from django.db.models.functions import Lower

from postgres_copy import CopyManager, CopyMapping

from .fields import MyIntegerField


class MockObject(models.Model):
    name = models.CharField(max_length=500)
    number = MyIntegerField(null=True, db_column="num")
    dt = models.DateField(null=True)
    parent = models.ForeignKey(
        "MockObject", on_delete=models.CASCADE, null=True, default=None
    )
    objects = CopyManager()

    class Meta:
        app_label = "tests"
        unique_together = ("name", "number")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if django.get_version() <= "5.1":
            self._meta.index_together = ("name", "number")
        else:
            self._meta.indexes = [models.Index(fields=["name", "number"])]

    def copy_name_template(self):
        return 'upper("%(name)s")'


class MockFKObject(models.Model):
    id = models.IntegerField(primary_key=True)
    name = models.CharField(max_length=500)
    number = MyIntegerField(null=True, db_column="num")
    dt = models.DateField(null=True)
    parent = models.ForeignKey(
        "MockFKObject", on_delete=models.CASCADE, null=True, default=None
    )
    objects = CopyManager()

    class Meta:
        app_label = "tests"

    def copy_name_template(self):
        return 'upper("%(name)s")'


class MockBlankObject(models.Model):
    name = models.CharField(max_length=500)
    number = MyIntegerField(null=True, db_column="num")
    dt = models.DateField(null=True)
    color = models.CharField(max_length=50, blank=True)
    parent = models.ForeignKey(
        "MockObject", on_delete=models.CASCADE, null=True, default=None
    )
    objects = CopyManager()

    class Meta:
        app_label = "tests"

    def copy_name_template(self):
        return 'upper("%(name)s")'


class ExtendedMockObject(models.Model):
    static_val = models.IntegerField()
    name = models.CharField(max_length=500)
    number = MyIntegerField(null=True, db_column="num")
    dt = models.DateField(null=True)
    static_string = models.CharField(max_length=5)
    objects = CopyManager()

    class Meta:
        app_label = "tests"

    def copy_name_template(self):
        return 'upper("%(name)s")'


class LimitedMockObject(models.Model):
    name = models.CharField(max_length=500)
    dt = models.DateField(null=True)
    objects = CopyManager()

    class Meta:
        app_label = "tests"

    def copy_name_template(self):
        return 'upper("%(name)s")'


class OverloadMockObject(models.Model):
    name = models.CharField(max_length=500)
    upper_name = models.CharField(max_length=500)
    lower_name = models.CharField(max_length=500)
    number = MyIntegerField(null=True, db_column="num")
    dt = models.DateField(null=True)
    objects = CopyManager()

    class Meta:
        app_label = "tests"

    def copy_upper_name_template(self):
        return 'upper("%(name)s")'

    def copy_lower_name_template(self):
        return 'lower("%(name)s")'


class HookedCopyMapping(CopyMapping):
    def pre_copy(self, cursor):
        self.ran_pre_copy = True

    def post_copy(self, cursor):
        self.ran_post_copy = True

    def pre_insert(self, cursor):
        self.ran_pre_insert = True

    def post_insert(self, cursor):
        self.ran_post_insert = True


class SecondaryMockObject(models.Model):
    text = models.CharField(max_length=500)
    objects = CopyManager()


class TwoKeysMockObject(models.Model):
    first = models.ForeignKey(MockObject, models.CASCADE, related_name="+")
    second = models.ForeignKey(MockObject, models.CASCADE, related_name="+")
    objects = CopyManager()


class IndexThenKeyMockObject(models.Model):
    number = models.IntegerField(db_index=True)
    first = models.ForeignKey(MockObject, models.CASCADE, related_name="+")
    objects = CopyManager()


class UniqueMockObject(models.Model):
    name = models.CharField(max_length=500, unique=True)
    objects = CopyManager()


class Member(models.Model):
    email = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=100, null=True)
    score = MyIntegerField(null=True, db_column="Total Score")
    objects = CopyManager()

    class Meta:
        app_label = "tests"


class Pair(models.Model):
    pk = models.CompositePrimaryKey("left", "right")
    left = models.IntegerField()
    right = models.IntegerField()
    label = models.CharField(max_length=100)
    objects = CopyManager()

    class Meta:
        app_label = "tests"


class Excluded(models.Model):
    """A table name that collides with PostgreSQL's EXCLUDED row."""

    email = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=100)
    objects = CopyManager()

    class Meta:
        app_label = "tests"
        db_table = "excluded"


class NullKey(models.Model):
    """Nulls count as equal in this unique rule."""

    code = models.CharField(max_length=10, null=True)
    name = models.CharField(max_length=100)
    objects = CopyManager()

    class Meta:
        app_label = "tests"
        constraints = (
            models.UniqueConstraint(
                fields=["code"], name="null_key_code", nulls_distinct=False
            ),
        )


class Handle(models.Model):
    """Unique through a constraint, so a test can change the column's collation."""

    login = models.CharField(max_length=100)
    name = models.CharField(max_length=100)
    objects = CopyManager()

    class Meta:
        app_label = "tests"
        constraints = (models.UniqueConstraint(fields=["login"], name="handle_login"),)


class Indexed(models.Model):
    """Every kind of index that `Meta.indexes` can declare."""

    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, db_index=True)
    number = models.IntegerField(null=True)
    objects = CopyManager()

    class Meta:
        app_label = "tests"
        indexes = (
            models.Index(fields=["name", "number"], name="indexed_pair"),
            models.Index(fields=["-number"], name="indexed_desc"),
            models.Index(fields=["code"], name="indexed_code_too"),
            models.Index(Lower("name"), name="indexed_lower"),
            models.Index(
                fields=["name"],
                condition=models.Q(number__gt=5),
                include=["code"],
                name="indexed_partial",
            ),
        )
