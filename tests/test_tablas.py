"""Las tablas salen de las partidas descargadas, y solo se sustituyen si la reconstrucción es fiable."""

import json
from contextlib import closing
from datetime import UTC, datetime

import duckdb
import pytest
from simulacion import (
    BRAZAL,
    CATALOGO,
    CUCHILLA,
    FILO,
    MANAMUNE,
    MARTILLO,
    MINUTO,
    MURAMANA,
    anulacion,
    compra,
    destruido,
    partida,
)

from item_race import crudos, descarga, tablas
from item_race.estado import ROLES
from item_race.tablas import COLUMNAS, InventariosIncorrectos, SinPartidas, procesar

EVENTOS = [
    compra(400_000, MARTILLO),
    compra(500_000, MANAMUNE),
    destruido(550_000, MANAMUNE),
    compra(700_000, CUCHILLA, 6),
    anulacion(701_000, compra=CUCHILLA, jugador=6),
    compra(800_000, FILO, 6),
]
FINALES = {1: [MURAMANA], 6: [FILO]}


@pytest.fixture(autouse=True)
def catalogo(monkeypatch):
    monkeypatch.setattr(tablas.catalogos, "cargar", lambda parche: CATALOGO)


@pytest.fixture
def crudas(tmp_path):
    return tmp_path / "crudas"


@pytest.fixture
def carpeta(tmp_path):
    return tmp_path / "tablas"


def descargar(crudas, identificador, datos, *, parche="16.24", inicio=1_796_860_800_000, descarte=None):
    """Deja la partida como la dejaría la descarga, o la descarta."""
    crudos.guardar(descarga.ruta(crudas, parche, identificador), json.dumps(datos).encode())
    with closing(descarga.Manifiesto(crudas / "manifiesto.sqlite")) as manifiesto:
        if descarte:
            manifiesto.descartar(identificador, parche, "ana", descarte)
        else:
            info = descarga._Info(gameVersion=f"{parche}.1.1", gameDuration=1230, gameStartTimestamp=inicio)
            manifiesto.anotar(identificador, parche, "ana", info, "hash")


def leer(carpeta, tabla, parche="16.24"):
    """Las filas de una tabla, como diccionarios y en su orden."""
    with duckdb.connect() as bd:
        relacion = bd.read_parquet(str(carpeta / tabla / f"{parche}.parquet"))
        return [dict(zip(relacion.columns, fila, strict=True)) for fila in relacion.fetchall()]


def test_genera_las_tres_tablas(crudas, carpeta):
    descargar(crudas, "EUW1_1", partida(EVENTOS, finales=FINALES))
    avisos = []
    procesar(["26.24"], crudas, carpeta, avisos.append)
    assert avisos == ["16.24: 1 partidas de 1. Inventario final correcto en 10 jugadores de 10"]
    assert sorted(f.relative_to(carpeta).as_posix() for f in carpeta.rglob("*") if f.is_file()) == [
        f"{tabla}/16.24.parquet" for tabla in sorted(COLUMNAS)
    ]
    comunes = {"parche": "16.24", "fecha": datetime(2026, 12, 10, tzinfo=UTC), "partida": "EUW1_1"}

    estado = leer(carpeta, "estado")
    assert len(estado) == 22 * 10  # del minuto 0 al 20, y el final
    assert estado[-10] == comunes | {
        "ms": 20 * MINUTO + 30_000,
        "lado": "A",
        "rol": "TOP",
        "campeon": "Campeón 1",
        "oro": 100,
        "oro_total": 500 + 21 * 310,
        "experiencia": 21 * 401,
        "inventario": [MANAMUNE],
    }

    completados = [(f["campeon"], f["ms"], f["objeto"]) for f in leer(carpeta, "completados")]
    assert completados == [("Campeón 1", 500_000, MANAMUNE), ("Campeón 6", 800_000, FILO)]


def test_las_features_llevan_lo_que_hay_que_predecir(crudas, carpeta):
    descargar(crudas, "EUW1_1", partida(EVENTOS, finales=FINALES))
    procesar(["16.24"], crudas, carpeta)
    features = leer(carpeta, "features")
    assert len(features) == 21 * 10  # sin el final, cuando ya no hay nada que predecir
    assert {columna for fila in features for columna, valor in fila.items() if valor is None} == {
        "siguiente",
        "siguiente_ms",
    }

    def en(minuto, campeon):
        fila = next(f for f in features if (f["ms"], f["campeon"]) == (minuto * MINUTO, f"Campeón {campeon}"))
        return fila, (fila["siguiente"], fila["siguiente_ms"])

    fila, pendiente = en(7, 1)
    assert (fila["oro"], fila["componentes"], fila["falta"]) == (100, 1050, 1750)
    assert fila["avance"] == {CUCHILLA: 1050, MANAMUNE: 1050}
    assert pendiente == (MANAMUNE, 500_000)
    assert en(7, 6)[1] == (FILO, 800_000)  # la Cuchilla se anuló
    assert en(9, 1)[1] == (None, None)
    assert en(14, 6)[1] == (None, None)


def test_van_en_orden_y_repetir_da_lo_mismo(crudas, carpeta):
    for n in range(3):
        descargar(crudas, f"EUW1_{n}", partida(EVENTOS, finales=FINALES), inicio=1_796_860_800_000 - n)
    descargar(crudas, "EUW1_7", partida(), descarte="muestra")
    descargar(crudas, "EUW1_8", partida(), parche="16.23")
    procesar(["16.24"], crudas, carpeta)
    primera = {tabla: leer(carpeta, tabla) for tabla in COLUMNAS}
    assert list(dict.fromkeys(f["partida"] for f in primera["features"])) == ["EUW1_2", "EUW1_1", "EUW1_0"]
    procesar(["16.24"], crudas, carpeta)
    assert {tabla: leer(carpeta, tabla) for tabla in COLUMNAS} == primera


def test_si_la_reconstruccion_falla_no_toca_las_tablas(crudas, carpeta):
    descargar(crudas, "EUW1_1", partida(EVENTOS, finales=FINALES))
    procesar(["16.24"], crudas, carpeta)
    antes = leer(carpeta, "features")
    descargar(crudas, "EUW1_2", partida(EVENTOS, finales={1: [BRAZAL], 6: [FILO]}))
    with pytest.raises(InventariosIncorrectos, match="correcto en 19 jugadores de 20"):
        procesar(["16.24"], crudas, carpeta)
    assert leer(carpeta, "features") == antes
    assert {p.name for p in carpeta.iterdir()} == set(COLUMNAS)  # ni deja restos


def test_se_salta_las_partidas_sin_los_diez_roles(crudas, carpeta):
    descargar(crudas, "EUW1_1", partida(EVENTOS, finales=FINALES))
    descargar(crudas, "EUW1_2", partida(roles=[*ROLES[:4], ""]))
    avisos = []
    procesar(["16.24"], crudas, carpeta, avisos.append)
    assert avisos == ["16.24: 1 partidas de 2. Inventario final correcto en 10 jugadores de 10"]


def test_avisa_si_no_hay_partidas_de_ese_parche(crudas, carpeta):
    with pytest.raises(SinPartidas, match=r"16\.24"):
        procesar(["16.24"], crudas, carpeta)
