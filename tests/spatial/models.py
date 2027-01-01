from django.contrib.gis.db import models

from postgres_copy import CopyManager


class Place(models.Model):
    name = models.CharField(max_length=100, unique=True)
    point = models.PointField(srid=4326, null=True)
    area = models.MultiPolygonField(srid=4326, null=True)
    spot = models.PointField(geography=True, null=True)
    objects = CopyManager()

    class Meta:
        app_label = "spatial"


class Zone(models.Model):
    """Reads shapes in Web Mercator and stores them as longitude and latitude."""

    name = models.CharField(max_length=100)
    geom = models.MultiPolygonField(srid=4326)
    objects = CopyManager()

    class Meta:
        app_label = "spatial"

    def copy_geom_template(self):
        return 'ST_Multi(ST_Transform(ST_GeomFromText("%(name)s", 3857), 4326))'
