import pytest
from pydantic import ValidationError

from apps.api.app.domains.catalog.schemas_stations import StationCreate


def test_estacion_coordenadas_validas():
    estacion = StationCreate(
        code="VILL-01",
        name="Estación Villarrica Centro",
        latitude=-39.28,
        longitude=-72.22,
    )
    assert estacion.latitude == -39.28


def test_estacion_rechaza_latitud_invalida():
    # Latitud fuera de [-90, 90] debe lanzar ValidationError
    with pytest.raises(ValidationError) as error_info:
        StationCreate(
            code="ERROR",
            name="Estación Error",
            latitude=-91.0,  # ¡Inválido!
            longitude=-72.0,
        )
    assert "latitude" in str(error_info.value)


def test_estacion_rechaza_longitud_invalida():
    # Longitud fuera de [-180, 180] debe lanzar ValidationError
    with pytest.raises(ValidationError) as error_info:
        StationCreate(
            code="ERROR",
            name="Estación Error",
            latitude=-39.0,
            longitude=181.5,  # ¡Inválido!
        )
    assert "longitude" in str(error_info.value)
