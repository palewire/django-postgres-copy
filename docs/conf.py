"""Configuration file for the Sphinx documentation builder."""

from datetime import UTC, datetime
from importlib.metadata import metadata
from importlib.metadata import version as distribution_version

import django
from django.conf import settings

# Importing the library's modules for autodoc needs configured Django settings.
settings.configure()
django.setup()

distribution = metadata("django-postgres-copy")
project = distribution["Name"]
author = distribution["Author"] or distribution["Author-email"]
version = distribution_version(project)
release = version
year = datetime.now(UTC).year
copyright = f"{year}, {author}"

language = "en"
templates_path = ["_templates"]
html_static_path = []
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]
pygments_style = "sphinx"

extensions = [
    "palewire",
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.intersphinx",
    "sphinx.ext.napoleon",
    "sphinx_copybutton",
]

autodoc_member_order = "bysource"
autodoc_typehints = "description"
autodoc_default_options = {
    "members": True,
    "member-order": "bysource",
    "show-inheritance": True,
}
autosummary_generate = True

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "django": (
        "https://docs.djangoproject.com/en/stable/",
        "https://docs.djangoproject.com/en/stable/_objects/",
    ),
}

linkcheck_timeout = 10
linkcheck_retries = 2

html_theme = "palewire"
html_baseurl = "https://palewi.re/docs/django-postgres-copy/"
palewire_layout = "narrow"
palewire_navigation = "minimal"
