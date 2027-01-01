"""Loading and exporting GeoDjango geometry fields."""

import csv
import io
import math

import pytest
from django.db import DataError, connection

from .models import Place, Zone

pytestmark = pytest.mark.django_db(transaction=True)

SQUARE = "((0 0, 0 1, 1 1, 1 0, 0 0))"


def rows(header: list[str], *values: list[str]) -> io.StringIO:
    """Write a CSV, quoting as needed.

    Args:
        header: The column names.
        *values: One list per row.

    Returns:
        The file.
    """
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(header)
    writer.writerows(values)
    output.seek(0)
    return output


@pytest.mark.parametrize(
    "text", ["POINT (1 2)", "SRID=4326;POINT(1 2)"], ids=["wkt", "ewkt"]
)
def test_points_load(text):
    Place.objects.from_csv(rows(["name", "point"], ["a", text]))
    point = Place.objects.get().point
    assert (point.x, point.y, point.srid) == (1, 2, 4326)


def test_another_srid_is_refused():
    with pytest.raises(DataError, match="SRID"):
        Place.objects.from_csv(rows(["name", "point"], ["a", "SRID=3857;POINT(1 2)"]))
    assert Place.objects.count() == 0


def test_geography_and_empty_values():
    Place.objects.from_csv(rows(["name", "spot"], ["a", "POINT (1 2)"], ["b", ""]))
    assert Place.objects.get(name="a").spot.y == 2
    assert Place.objects.get(name="b").spot is None


def test_a_single_polygon_becomes_a_multipolygon():
    """PostGIS converts it, so shapefiles that mix the two load as they are."""
    Place.objects.from_csv(
        rows(
            ["name", "area"],
            ["one", f"POLYGON {SQUARE}"],
            ["many", f"MULTIPOLYGON ({SQUARE})"],
        )
    )
    assert [place.area.geom_type for place in Place.objects.all()] == [
        "MultiPolygon"
    ] * 2


def test_a_template_can_reproject():
    Zone.objects.from_csv(
        rows(["name", "geom"], ["a", "POLYGON ((0 0, 0 1000, 1000 1000, 0 0))"])
    )
    zone = Zone.objects.get()
    assert zone.geom.srid == 4326
    assert 0 < zone.geom.extent[2] < 0.01


def test_a_very_large_shape():
    count = 50_000
    ring = [
        f"{math.cos(2 * math.pi * i / count):.9f} "
        f"{math.sin(2 * math.pi * i / count):.9f}"
        for i in range(count)
    ]
    text = f"POLYGON (({', '.join([*ring, ring[0]])}))"
    assert len(text) > 1_000_000
    Zone.objects.from_csv(rows(["name", "geom"], ["big", text]))
    assert Zone.objects.get().geom.num_coords == count + 1


@pytest.mark.parametrize("fields", [(), ("name", "point", "area")])
def test_export_loads_again(fields):
    Place.objects.from_csv(
        rows(
            ["name", "point", "area"],
            ["a", "POINT (1 2)", f"MULTIPOLYGON ({SQUARE})"],
        )
    )
    before = Place.objects.get()
    exported = Place.objects.to_csv(None, *fields).decode()
    Place.objects.all().delete()
    Place.objects.from_csv(io.StringIO(exported))
    after = Place.objects.get()
    assert after.point.equals_exact(before.point)
    assert after.area.equals_exact(before.area)


def test_upsert_moves_a_point():
    options = {
        "update_conflicts": True,
        "unique_fields": ["name"],
        "update_fields": ["point"],
        "ignore_unchanged": True,
    }

    def load(point: str) -> int:
        return Place.objects.from_csv(rows(["name", "point"], ["a", point]), **options)

    assert load("POINT (1 2)") == 1
    assert load("POINT (1 2)") == 0
    assert load("POINT (3 4)") == 1
    assert Place.objects.get().point.x == 3


def test_spatial_indexes_survive_dropping():
    def indexes() -> set[str]:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT indexdef FROM pg_indexes WHERE tablename = %s",
                [Place._meta.db_table],
            )
            return {row[0] for row in cursor.fetchall()}

    before = indexes()
    assert any("gist" in definition for definition in before)
    Place.objects.from_csv(
        rows(["name", "point"], ["a", "POINT (1 2)"]),
        drop_constraints=True,
        drop_indexes=True,
    )
    assert indexes() == before
