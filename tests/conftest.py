import os
from pathlib import Path

from django.conf import settings

ROOT_DIR = Path(__file__).parent.parent
PG_USER = os.environ.get("PG_USER", "postgres")
PG_HOST = os.environ.get("PG_HOST", "localhost")
PG_PORT = int(os.environ.get("PG_PORT", "5432"))

# The GeoDjango tests need PostGIS and GDAL, so they run on their own with
# `make test-postgis`.
POSTGIS = os.environ.get("POSTGIS") == "1"
ENGINE = (
    "django.contrib.gis.db.backends.postgis"
    if POSTGIS
    else "django.db.backends.postgresql_psycopg2"
)
APPS = ("django.contrib.gis", "tests", "tests.spatial") if POSTGIS else ("tests",)
collect_ignore = [] if POSTGIS else ["spatial"]


def pytest_configure():
    settings.configure(
        DATABASES={
            "default": {
                "HOST": PG_HOST,
                "PORT": PG_PORT,
                "NAME": "test",
                "USER": PG_USER,
                "ENGINE": ENGINE,
            },
            "other": {
                "HOST": PG_HOST,
                "PORT": PG_PORT,
                "NAME": "test_alternative",
                "USER": PG_USER,
                "ENGINE": ENGINE,
            },
            "sqlite": {"NAME": "sqlite", "ENGINE": "django.db.backends.sqlite3"},
            "secondary": {
                "HOST": PG_HOST,
                "PORT": PG_PORT,
                "NAME": "test_secondary",
                "USER": PG_USER,
                "ENGINE": ENGINE,
            },
        },
        INSTALLED_APPS=APPS,
        DATABASE_ROUTERS=["tests.router.CustomRouter"],
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        LOGGING={
            "version": 1,
            "disable_existing_loggers": False,
            "handlers": {
                "file": {
                    "level": "DEBUG",
                    "class": "logging.FileHandler",
                    "filename": ROOT_DIR / "tests.log",
                },
            },
            "formatters": {
                "verbose": {
                    "format": "%(levelname)s|%(asctime)s|%(module)s|%(message)s",
                    "datefmt": "%d/%b/%Y %H:%M:%S",
                }
            },
            "loggers": {
                "postgres_copy": {
                    "handlers": ["file"],
                    "level": "DEBUG",
                    "propagate": True,
                },
            },
        },
    )
