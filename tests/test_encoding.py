"""Filter values outside Latin-1 must reach the database unchanged."""

import pytest

from .models import MockObject

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("name", ["björn", "José", "漢字", "🐘", "O'B", "100%"])
@pytest.mark.parametrize("lookup", ["name", "name__in", "name__contains"])
def test_export_filtered_by_any_text(name, lookup):
    MockObject.objects.create(name=name, number=1)
    MockObject.objects.create(name="other", number=2)
    value = [name, "zzz"] if lookup == "name__in" else name
    out = MockObject.objects.filter(**{lookup: value}).to_csv(None, "name")
    assert out.decode().split()[1:] == [name]


def test_export_filtered_by_a_number():
    """Numbers need no text encoding, and still filter correctly."""
    MockObject.objects.create(name="ben", number=1)
    MockObject.objects.create(name="other", number=2)
    out = MockObject.objects.filter(number=1).to_csv(None, "name")
    assert out.decode().split()[1:] == ["ben"]
