# django-postgres-copy

Quickly import and export delimited data with Django support for PostgreSQL's COPY command

```{contents} Table of contents
:depth: 1
:local:
```

## Why and what for?

[The people](https://californiacivicdata.org/about/) who made this library are data journalists. We are often downloading, cleaning and analyzing new data.

That means we write a load of loaders. In the past we did this by looping through each row and saving it to the database using the Django's ORM [create method](https://docs.djangoproject.com/en/dev/ref/models/querysets/#django.db.models.query.QuerySet.create).

```python
import csv
from myapp.models import MyModel

data = csv.DictReader(open("./data.csv"))
for row in data:
    MyModel.objects.create(name=row["NAME"], number=row["NUMBER"])
```

That works, but if you have a big file Django will rack up a database query for each row. That can take a long time to finish.

Lucky for us, PostgreSQL has a built-in tool called [COPY](https://www.postgresql.org/docs/current/sql-copy.html) that hammers data in and out the database with one quick query.

This package tries to make using COPY as easy as any other database routine supported by Django. It is implemented by a custom [model manager](https://docs.djangoproject.com/en/dev/topics/db/managers/).

Here's how it imports a CSV to a database table.

```python
from myapp.models import MyModel

MyModel.objects.from_csv(
    "./data.csv",  # The path to a source file (a Python file object is also acceptable)
    dict(name="NAME", number="NUMBER"),  # A crosswalk of model fields to CSV headers.
)
```

And here's how it exports a database table to a CSV.

```python
from myapp.models import MyModel

MyModel.objects.to_csv("./data.csv")
```

## Installation

The package can be installed from the Python Package Index with `pip`.

```bash
$ pip install django-postgres-copy
```

You will have to have Django, PostgreSQL and an adapter between the two, such as [psycopg2](https://www.psycopg.org/docs/) or [psycopg 3](https://www.psycopg.org/psycopg3/)), installed to put this library to use.

## An example

It all starts with a CSV file you'd like to load into your database. This library is intended to be used with large files but here's something simple as an example.

```text
name,number,date
ben,1,2012-01-01
joe,2,2012-01-02
jane,3,2012-01-03
```

A Django model that corresponds to the data might look something like this. It should have our custom manager attached.

```{code-block} python
:emphasize-lines: 2,9

from django.db import models
from postgres_copy import CopyManager


class Person(models.Model):
    name = models.CharField(max_length=500)
    number = models.IntegerField(null=True)
    date = models.DateField(null=True)
    objects = CopyManager()
```

If the model hasn't been created in your database, that needs to happen.

```bash
$ python manage.py migrate
```

### How to import data

Here's how to create a script to import CSV data into the model. Our favorite way to do this is to write a [custom Django management command](https://docs.djangoproject.com/en/2.2/howto/custom-management-commands/).

```{code-block} python
:emphasize-lines: 1,8-11

from myapp.models import Person
from django.core.management.base import BaseCommand


class Command(BaseCommand):

    def handle(self, *args, **kwargs):
        # Since the CSV headers match the model fields,
        # you only need to provide the file's path (or a Python file object)
        insert_count = Person.objects.from_csv("/path/to/my/import.csv")
        print(f"{insert_count} records inserted")
```

Run your loader.

```bash
$ python manage.py myimportcommand
```

### How to export data

```{code-block} python
:emphasize-lines: 1,8-10

from myapp.models import Person
from django.core.management.base import BaseCommand


class Command(BaseCommand):

    def handle(self, *args, **kwargs):
        # All this method needs is the path to your CSV.
        # (If you don't provide one, the method will return the CSV as a string.)
        Person.objects.to_csv("/path/to/my/export.csv")
```

Run your exporter and that's it.

```bash
$ python manage.py myexportcommand
```

That's it. You can even export your queryset after any filters or other tricks. This will work:

```python
Person.objects.exclude(name="BEN").to_csv("/path/to/my/export.csv")
```

And so will something like this:

```python
Person.objects.annotate(name_count=Count("name")).to_csv("/path/to/my/export.csv")
```

## Import options

The `from_csv` manager method has the following arguments and keywords options. Returns the number of records added.

```{method} from_csv(csv_path_or_obj[, mapping=None, drop_constraints=False, drop_indexes=False, using=None, delimiter=',', null=None, force_not_null=None, force_null=None, encoding=None, static_mapping=None, temp_table_name=None])
```

| Argument | Description |
|----|----|
| `csv_path_or_obj` | The path to the delimited data file, or a Python file object containing delimited data |

| Keyword Argument | Description |
|----|----|
| `mapping` | A (optional) dictionary: keys are strings corresponding to the model field, and values correspond to string field names for the CSV header. If not informed, the mapping is generated based on the CSV file header. |
| `drop_constraints` | Specify True to drop constraints before loading and restore them afterward. It can speed up large loads. See [Speeding up large loads](#speeding-up-large-loads). The default is False, and it cannot be True with `update_conflicts`. |
| `drop_indexes` | Specify True to drop indexes before loading and restore them afterward. It can speed up large loads. See [Speeding up large loads](#speeding-up-large-loads). The default is False, and it cannot be True with `update_conflicts`. |
| `delimiter` | The character that separates values in the data file. By default it is ",". This must be a single one-byte character. |
| `quote_character` | Specifies the quoting character to be used when a data value is quoted. The default is double-quote. This must be a single one-byte character. |
| `null` | Specifies the string that represents a null value. The default is an unquoted empty string. This must be a single one-byte character. |
| `force_not_null` | Specifies which columns should ignore matches against the null string. Empty values in these columns will remain zero-length strings rather than becoming nulls. The default is None. If passed, this must be list of column names. |
| `force_null` | Specifies which columns should register matches against the null string, even if it has been quoted. In the default case where the null string is empty, this converts a quoted empty string into NULL. The default is None. If passed, this must be list of column names. |
| `encoding` | Specifies the character set encoding of the strings in the CSV data source. For example, `'latin-1'`, `'utf-8'`, and `'cp437'` are all valid encoding parameters. |
| `ignore_conflicts` | Specify True to ignore unique constraint or exclusion constraint violation errors. The default is False. |
| `update_conflicts` | Specify True to update rows that already exist. See [Updating existing rows](#updating-existing-rows). The default is False. |
| `unique_fields` | With `update_conflicts`, the fields that identify an existing row. |
| `update_fields` | With `update_conflicts`, the fields to overwrite on it. |
| `ignore_unchanged` | With `update_conflicts`, specify True to leave rows alone when nothing would change. The default is False. |
| `using` | Sets the database to use when importing data. If it is not given, the database chosen with `using()` or `db_manager()` is used, and otherwise the one your database router picks for writes. |
| `static_mapping` | Set model attributes not in the CSV the same for every row in the database by providing a dictionary with the name of the columns as keys and the static inputs as values. |
| `temp_table_name` | Set the name of the temporary database table name used to stage data during import. If not provided, a name will be generated on the fly. The generated name is not guaranteed to be unique, which could negatively impact parallel import operations. |

The whole load runs in one transaction. If it fails, for instance on a duplicate value, the error is raised and the table keeps its old rows, constraints and indexes. While constraints or indexes are dropped, other queries on the table wait until the load finishes.

### Speeding up large loads

By default, a load leaves your table's constraints and indexes in place. For a large load you can drop them first and rebuild them afterward, which is often much faster.

```{code-block} python
Person.objects.from_csv("people.csv", drop_constraints=True, drop_indexes=True)
```

**Turn it on** when you are filling an empty table with many rows, or adding more than roughly a tenth of what is already there. **Leave it off** for smaller additions, because rebuilding covers the whole table.

Seconds taken on one test table with a foreign key, two indexed fields and a `unique_together`, on PostgreSQL 18:

| Rows already there | Rows loaded | Off | On |
|----|----|----|----|
| 0 | 1,000 | 0.02 | 0.05 |
| 0 | 40,000 | 0.73 | 0.36 |
| 0 | 5,000,000 | 129 | 28 |
| 100,000 | 1,000 | 0.03 | 0.67 |
| 100,000 | 1,000,000 | 21 | 7 |
| 1,000,000 | 40,000 | 0.9 | 4.2 |
| 10,000,000 | 1,000 | 0.06 | 31 |
| 10,000,000 | 1,000,000 | 41 | 35 |
| 10,000,000 | 5,000,000 | 199 | 58 |

Your results will depend on your tables and server. Rules set by `unique_together`, relations and `db_index` are dropped, as are the indexes in `Meta.indexes`. Rules in `Meta.constraints` stay in place. While they are dropped, other queries on the table wait until the load finishes, and the load cannot run inside a transaction block.

### Loading only some columns

Your CSV can have more columns than your model needs. Name the ones you want in `mapping` and the rest are ignored. For a file with the columns `NAME`, `NUMBER`, `DATE` and `NOTES`:

```{code-block} python
Person.objects.from_csv("people.csv", mapping=dict(name="NAME", number="NUMBER"))
```

A model field you leave out must be one the database can fill itself: a column that allows null, has a database default (such as an automatic primary key or a field with `db_default`), or is set with `static_mapping`. Django's `default` values are not applied during a load.

### Transforming data

By default, the COPY command cannot transform data on-the-fly as it is loaded into the database.

This library first loads the data into a temporary table before inserting all records into the model table. So it is possible to use PostgreSQL's built-in SQL methods to modify values during the insert.

As an example, imagine a CSV that includes a column of yes and no values that you wanted to store in the database as 1 or 0 in an integer field.

```text
NAME,VALUE
ben,yes
joe,no
```

A model to store the data as you'd prefer to might look like this.

```python
from django.db import models
from postgres_copy import CopyManager


class Person(models.Model):
    name = models.CharField(max_length=500)
    value = models.IntegerField()
    objects = CopyManager()
```

But if the CSV file was loaded directly into the database, you would receive a data type error when the 'yes' and 'no' strings were inserted into the integer field.

This library offers two ways you can transform that data during the insert.

#### Custom-field transformations

One approach is to create a custom Django field.

You can provide a SQL statement for how to transform the data during the insert into the model table. The transformation must include a string interpolation keyed to "name", where the title of the database column will be slotted.

This example uses a [CASE statement](https://www.postgresql.org/docs/current/plpgsql-control-structures.html) to transforms the data.

```python
from django.db.models.fields import IntegerField


class MyIntegerField(IntegerField):
    copy_template = """
        CASE
            WHEN "%(name)s" = 'yes' THEN 1
            WHEN "%(name)s" = 'no' THEN 0
        END
    """
```

Back in the models file the custom field can be substituted for the default.

```{code-block} python
:emphasize-lines: 3,8

from django.db import models
from postgres_copy import CopyManager
from myapp.fields import MyIntegerField


class Person(models.Model):
    name = models.CharField(max_length=500)
    value = MyIntegerField()
    objects = CopyManager()
```

Run your loader and it should finish fine.

#### Model-method transformations

A second approach is to provide a SQL string for how to transform a field during the insert on the model itself. This lets you specify different transformations for different fields of the same type.

You must name the method so that the field name is sandwiched between `copy_` and `_template`. It must return a SQL statement with a string interpolation keyed to "name", where the name of the database column will be slotted.

For the example above, the model might be modified to look like this.

```{code-block} python
:emphasize-lines: 10-16

from django.db import models
from postgres_copy import CopyManager


class Person(models.Model):
    name = models.CharField(max_length=500)
    value = models.IntegerField()
    objects = CopyManager()

    def copy_value_template(self):
        return """
          CASE
              WHEN "%(name)s" = 'yes' THEN 1
              WHEN "%(name)s" = 'no' THEN 0
          END
          """
```

And that's it.

Here's another example of a common issue, transforming the CSV's date format to one PostgreSQL and Django will understand.

```python
def copy_mydatefield_template(self):
    return """
        CASE
            WHEN "%(name)s" = '' THEN NULL
            ELSE to_date("%(name)s", 'MM/DD/YYYY') /* The source CSV's date pattern can be set here. */
        END
    """
```

It's important to handle empty strings (by converting them to NULL) in this example. PostgreSQL will accept empty strings, but Django won't be able to ingest the field and you'll get a strange "year out of range" error when you call something like `MyModel.objects.all()`.

### Inserting static values

If your model has columns that are not in the CSV, you can set static values for what is inserted using the `static_mapping` keyword argument. It will insert the provided values into every row in the database.

An example could be if you want to include the name of the source CSV file along with each row.

Your model might look like this:

```{code-block} python
:emphasize-lines: 8

from django.db import models
from postgres_copy import CopyManager


class Person(models.Model):
    name = models.CharField(max_length=500)
    number = models.IntegerField()
    source_csv = models.CharField(max_length=500)
    objects = CopyManager()
```

And your loader would look like this:

```{code-block} python
:emphasize-lines: 11

from myapp.models import Person
from django.core.management.base import BaseCommand


class Command(BaseCommand):

    def handle(self, *args, **kwargs):
        Person.objects.from_csv(
            "/path/to/my/data.csv",
            dict(name="NAME", number="NUMBER"),
            static_mapping={"source_csv": "data.csv"},
        )
```

### Extending with hooks

The `from_csv` method connects with a lower level `CopyMapping` class with optional hooks that run before and after the COPY statement. They run first when the CSV is into a temporary table and then again before and after the INSERT statement that then slots data into your model's table.

If you have extra steps or more complicated logic you'd like to work into a loading routine, `CopyMapping` and its hooks provide an opportunity to extend the base library.

To try them out, subclass `CopyMapping` and fill in as many of the optional hook methods below as you need.

```python
from postgres_copy import CopyMapping


class HookedCopyMapping(CopyMapping):
    def pre_copy(self, cursor):
        print("pre_copy!")
        # Doing whatever you'd like here

    def post_copy(self, cursor):
        print("post_copy!")
        # And here

    def pre_insert(self, cursor):
        print("pre_insert!")
        # And here

    def post_insert(self, cursor):
        print("post_insert!")
        # And finally here
```

Now you can run that subclass directly rather than via a manager. The only differences are that model is the first argument `CopyMapping`, which creates an object that is executed with a call to its `save` method.

```{code-block} python
:emphasize-lines: 2,9-16

from myapp.models import Person
from myapp.loaders import HookedCopyMapping
from django.core.management.base import BaseCommand


class Command(BaseCommand):

    def handle(self, *args, **kwargs):
        # Note that we're using HookedCopyMapping here
        c = HookedCopyMapping(
            Person,
            "/path/to/my/data.csv",
            dict(name="NAME", number="NUMBER"),
        )
        # Then save it.
        c.save()
```

### Updating existing rows

To add new rows and update the ones already there, often called an "upsert", use the same options as Django's [`bulk_create`](https://docs.djangoproject.com/en/stable/ref/models/querysets/#bulk-create).

```{code-block} python
Person.objects.from_csv(
    "people.csv",
    mapping=dict(email="EMAIL", name="NAME", number="NUMBER"),
    update_conflicts=True,
    unique_fields=["email"],
    update_fields=["name", "number"],
)
```

`unique_fields` must match a unique constraint on the table, such as a field with `unique=True`, a `unique_together` or the primary key (`"pk"`). The return value is the number of rows added or updated.

Every matching row is rewritten, as in Django. For large files that mostly repeat what you have, add `ignore_unchanged=True` to skip rows where the `update_fields` are already the same. Skipped rows are not counted.

Things to know:

- Every field in `unique_fields` and `update_fields` must come from the CSV or `static_mapping`.
- The same key may not appear twice in one file. The load fails and nothing changes.
- A null in a unique field never matches anything, so that row is added.
- Django's `default`, `auto_now` and `auto_now_add` values are not applied. Provide them with `static_mapping` or as database defaults.
- Constraints and indexes are not dropped during an upsert.
- Unique constraints with a condition are not supported.

### Returning the new IDs

To learn which rows were inserted, add a `RETURNING` clause to the insert and read the result in the `post_insert` hook.

```{code-block} python
from postgres_copy import CopyMapping


class ReturningCopyMapping(CopyMapping):
    def insert_suffix(self):
        suffix = super().insert_suffix().strip().removesuffix(";")
        return f'{suffix} RETURNING "{self.model._meta.pk.column}"'

    def post_insert(self, cursor):
        self.inserted_ids = [row[0] for row in cursor.fetchall()]
```

Run it the same way as the subclass above, then read the IDs.

```{code-block} python
c = ReturningCopyMapping(Person, "people.csv", dict(name="NAME", number="NUMBER"))
c.save()
people = Person.objects.filter(pk__in=c.inserted_ids)
```

With `ignore_conflicts=True`, only the rows that were actually inserted are returned.

## GeoDjango geometry fields

Geometry fields load like any other. Write each value as [WKT](https://en.wikipedia.org/wiki/Well-known_text_representation_of_geometry), such as `POINT (-73.98 40.75)`, which is what GeoPandas writes to a CSV. A value without an SRID takes the field's, and one with a different SRID is refused.

```{code-block} python
Place.objects.from_csv("places.csv", mapping=dict(name="NAME", point="GEOMETRY"))
```

A single polygon loaded into a `MultiPolygonField` is converted to a multipolygon.

If your file uses a different coordinate system from your field, reproject it with a [field template](#transforming-data), named after your model field. This one reads Web Mercator values into a longitude and latitude field:

```{code-block} python
class Zone(models.Model):
    geom = models.MultiPolygonField(srid=4326)
    objects = CopyManager()

    def copy_geom_template(self):
        return 'ST_Multi(ST_Transform(ST_GeomFromText("%(name)s", 3857), 4326))'
```

## Export options

The `to_csv` manager method only requires one argument, the path to where the CSV should be exported. It also allows users to optionally limit or expand the fields written out by providing them as additional parameters. Other options allow for configuration of the output file.

```{method} to_csv(csv_path [, \*fields, delimiter=',', header=True, null=None, encoding=None, escape=None, quote=None, force_quote=None])
```

| Argument | Description |
|----|----|
| `csv_path` | The path to a file to write out the CSV. Also accepts file-like objects. Optional. If you don't provide one, the comma-delimited data is returned as a string. |
| `fields` | Strings corresponding to the model fields to be exported. All fields on the model are exported by default. Fields on related models can be included with Django's double underscore notation. Optional. |
| `delimiter` | String that will be used as a delimiter for the CSV file. Optional. |
| `header` | Boolean determines if the header should be exported. Optional. |
| `null` | String to populate exported null values with. Default is an empty string. Optional. |
| `encoding` | The character encoding that should be used for the file being written. Optional. |
| `escape` | The escape character to be used. Optional. |
| `quote` | The quote character to be used. Optional. |
| `force_quote` | Force fields to be quoted in the CSV. Default is None. A field name or list of field names can be submitted. Pass in True or "\*" to quote all fields. Optional. |

### Reducing the exported fields

You can reduce the number of fields exported by providing the ones you want as a list to the `to_csv` method.

Your model might look like this:

```python
from django.db import models
from postgres_copy import CopyManager


class Person(models.Model):
    name = models.CharField(max_length=500)
    number = models.IntegerField()
    objects = CopyManager()
```

You could export only the name field by providing it as an extra parameter.

```{code-block} python
:emphasize-lines: 8

from myapp.models import Person
from django.core.management.base import BaseCommand


class Command(BaseCommand):

    def handle(self, *args, **kwargs):
        Person.objects.to_csv("/path/to/my/export.csv", "name")
```

### Increasing the exported fields

In cases where your model is connected to other tables with a foreign key, you can increase the number of fields exported to included related tables using Django's double underscore notation.

Your models might look like this:

```python
from django.db import models
from postgres_copy import CopyManager


class Hometown(models.Model):
    name = models.CharField(max_length=500)
    objects = CopyManager()


class Person(models.Model):
    name = models.CharField(max_length=500)
    number = models.IntegerField()
    hometown = models.ForeignKey(Hometown)
    objects = CopyManager()
```

You can reach across to related tables during an export by adding their fields to the export method.

```{code-block} python
:emphasize-lines: 8-10

from myapp.models import Person
from django.core.management.base import BaseCommand


class Command(BaseCommand):

    def handle(self, *args, **kwargs):
        Person.objects.to_csv(
            "/path/to/my/export.csv", "name", "number", "hometown__name"
        )
```

## API reference

```{eval-rst}
.. currentmodule:: postgres_copy
```

### Manager and queryset

```{eval-rst}
.. autoclass:: CopyManager
```

```{eval-rst}
.. autoclass:: CopyQuerySet
```

### Importing

```{eval-rst}
.. autoclass:: CopyMapping
```

### Exporting

```{eval-rst}
.. autoclass:: CopyToQuery
```

```{eval-rst}
.. autoclass:: SQLCopyToCompiler
```

## Open-source resources

- Code: [github.com/palewire/django-postgres-copy](https://github.com/palewire/django-postgres-copy)
- Issues: [github.com/palewire/django-postgres-copy/issues](https://github.com/palewire/django-postgres-copy/issues)
- Packaging: [pypi.python.org/pypi/django-postgres-copy](https://pypi.org/project/django-postgres-copy/)
- Testing: [github.com/palewire/django-postgres-copy/actions](https://github.com/palewire/django-postgres-copy/actions/workflows/continuous-deployment.yaml)
