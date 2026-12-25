"""La página lee la última predicción de cada partida mientras el recolector escribe."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest
from simulacion import CATALOGO, CUCHILLA, FILO

from item_race.estado import PUESTOS
from item_race.marcador import Marca, Marcador
from item_race.prediccion import Candidato, Prediccion

LLEGADA = datetime(2027, 1, 15, 17, 5, 1, tzinfo=UTC)


@pytest.fixture
def ruta(tmp_path):
    return tmp_path / "directo" / "predicciones.sqlite"


@pytest.fixture
def marcador(ruta):
    with closing(Marcador(ruta)) as abierto:
        yield abierto


@pytest.fixture
def pagina(marcador, ruta):
    with closing(sqlite3.connect(ruta, autocommit=True)) as bd:
        yield bd


def marca(segundos=600, numero=1):
    generada = datetime(2027, 1, 15, 17, 0, 0, tzinfo=UTC)
    return Marca(numero, "Equipo Azul", "Equipo Rojo", segundos, generada, LLEGADA)


def predicciones(restante=2000, objetos=(FILO, CUCHILLA)):
    candidatos = tuple(
        Candidato(CATALOGO.completados[objeto], 0.6 / n, restante * n) for n, objeto in enumerate(objetos, start=1)
    )
    return [Prediccion(lado, rol, f"{rol} {lado}", candidatos) for lado, rol in PUESTOS]


def leer(bd, tabla):
    return bd.execute(f"SELECT * FROM {tabla}").fetchall()


def test_guarda_lo_que_ensena_la_pagina(marcador, pagina):
    marcador.publicar("7", marca(), predicciones())
    assert leer(pagina, "partidas") == [
        ("7", 1, "Equipo Azul", "Equipo Rojo", 600, "2027-01-15T17:00:00+00:00", "2027-01-15T17:05:01+00:00")
    ]
    filas = leer(pagina, "predicciones")
    assert len(filas) == 10 * 2
    assert filas[:2] == [
        ("7", "A", "TOP", "TOP A", 1, "Filo", 0.6, 2000),
        ("7", "A", "TOP", "TOP A", 2, "Cuchilla", 0.3, 4000),
    ]


def test_cada_prediccion_sustituye_a_la_anterior_de_su_serie(marcador, pagina):
    marcador.publicar("7", marca(), predicciones())
    marcador.publicar("8", marca(), predicciones())
    marcador.publicar("7", marca(segundos=610), predicciones(restante=1500, objetos=(CUCHILLA,)))
    assert dict(pagina.execute("SELECT serie, segundos FROM partidas")) == {"7": 610, "8": 600}
    cuantas = "SELECT serie, count(*), min(oro_restante) FROM predicciones GROUP BY serie ORDER BY serie"
    assert pagina.execute(cuantas).fetchall() == [("7", 10, 1500), ("8", 20, 2000)]
    marcador.quitar("7")
    assert {serie for serie, *_ in leer(pagina, "partidas") + leer(pagina, "predicciones")} == {"8"}


def test_la_pagina_lee_mientras_se_escribe(marcador, pagina):
    """Lo que ha empezado a leer no cambia a mitad, y tampoco frena al recolector."""
    assert pagina.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    marcador.publicar("7", marca(), predicciones())
    pagina.execute("BEGIN")
    assert pagina.execute("SELECT segundos FROM partidas").fetchall() == [(600,)]
    marcador.publicar("7", marca(segundos=610), predicciones(restante=1500))
    assert pagina.execute("SELECT min(oro_restante) FROM predicciones").fetchone() == (2000,)
    pagina.execute("COMMIT")
    assert pagina.execute("SELECT min(oro_restante) FROM predicciones").fetchone() == (1500,)


def test_si_algo_falla_se_queda_la_prediccion_anterior(marcador, pagina):
    marcador.publicar("7", marca(), predicciones())
    repetidas = predicciones(restante=1500) * 2
    with pytest.raises(sqlite3.IntegrityError):
        marcador.publicar("7", marca(segundos=610), repetidas)
    assert pagina.execute("SELECT segundos FROM partidas").fetchall() == [(600,)]
    assert pagina.execute("SELECT count(*), min(oro_restante) FROM predicciones").fetchone() == (20, 2000)


def test_empieza_vacio_aunque_la_pagina_este_abierta(marcador, pagina, ruta):
    marcador.publicar("7", marca(), predicciones())
    assert len(leer(pagina, "partidas")) == 1
    with closing(Marcador(ruta)):
        assert leer(pagina, "partidas") == leer(pagina, "predicciones") == []
