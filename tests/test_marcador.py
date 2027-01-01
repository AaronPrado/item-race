"""La página lee la última predicción de cada partida mientras el recolector escribe."""

import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from functools import partial

import pytest
from simulacion import CATALOGO, CUCHILLA, FILO

from item_race.estado import PUESTOS
from item_race.marcador import Campeon, Marca, Marcador, Opcion, leer
from item_race.prediccion import Candidato, Prediccion

LLEGADA = datetime(2027, 1, 15, 17, 5, 1, tzinfo=UTC)


@pytest.fixture
def ruta(tmp_path):
    return tmp_path / "directo" / "predicciones.sqlite"


@pytest.fixture
def marcador(ruta):
    with closing(Marcador(ruta)) as abierto:
        yield abierto


def marca(segundos=600, numero=1):
    generada = datetime(2027, 1, 15, 17, 0, 0, tzinfo=UTC)
    return Marca(numero, "Equipo Azul", "Equipo Rojo", segundos, generada, LLEGADA)


def predicciones(restante=2000, objetos=(FILO, CUCHILLA)):
    candidatos = tuple(
        Candidato(CATALOGO.completados[objeto], 0.6 / n, restante * n) for n, objeto in enumerate(objetos, start=1)
    )
    return [Prediccion(lado, rol, f"{rol} {lado}", candidatos) for lado, rol in PUESTOS]


def resumen(ruta):
    """De cada partida, su reloj y el oro que le falta a cada campeón para el primer objeto, sin repetir."""
    return [
        (partida.marca.segundos, {campeon.opciones[0].oro_restante for campeon in partida.campeones.values()})
        for partida in leer(ruta)
    ]


def test_la_pagina_lee_lo_publicado(marcador, ruta):
    marcador.publicar("7", marca(), predicciones())
    [partida] = leer(ruta)
    assert partida.marca == marca()
    opciones = (Opcion("Filo", 0.6, 2000), Opcion("Cuchilla", 0.3, 4000))
    assert partida.campeones == {(lado, rol): Campeon(f"{rol} {lado}", opciones) for lado, rol in PUESTOS}


def test_si_nunca_se_ha_ejecutado_no_hay_partidas(ruta):
    assert leer(ruta) == []
    assert not ruta.exists()


def test_cada_prediccion_sustituye_a_la_anterior_de_su_serie(marcador, ruta):
    marcador.publicar("8", marca(), predicciones())
    marcador.publicar("7", marca(), predicciones())
    marcador.publicar("7", marca(segundos=610), predicciones(restante=1500, objetos=(CUCHILLA,)))
    assert resumen(ruta) == [(610, {1500}), (600, {2000})]  # por serie, para que no cambien de sitio
    marcador.quitar("7")
    assert resumen(ruta) == [(600, {2000})]


@pytest.mark.parametrize("reinicio", [False, True])
def test_lo_que_se_escribe_mientras_lee_no_se_mezcla(reinicio, marcador, ruta, monkeypatch):
    """Ni frena al recolector, aunque acabe de reiniciarse y vacíe las tablas."""

    class ConEscritura(sqlite3.Connection):
        def execute(self, orden, *resto):
            leido = super().execute(orden, *resto)
            if orden.startswith("SELECT * FROM partidas"):
                if reinicio:
                    Marcador(ruta).close()
                marcador.publicar("7", marca(segundos=610), predicciones(restante=1500))
            return leido

    marcador.publicar("7", marca(), predicciones())
    with monkeypatch.context() as parche:
        parche.setattr(sqlite3, "connect", partial(sqlite3.connect, factory=ConEscritura))
        assert resumen(ruta) == [(600, {2000})]
    assert resumen(ruta) == [(610, {1500})]


def test_si_algo_falla_se_queda_la_prediccion_anterior(marcador, ruta):
    marcador.publicar("7", marca(), predicciones())
    repetidas = predicciones(restante=1500) * 2
    with pytest.raises(sqlite3.IntegrityError):
        marcador.publicar("7", marca(segundos=610), repetidas)
    assert resumen(ruta) == [(600, {2000})]


def test_se_lee_aunque_el_recolector_se_haya_cortado(marcador, ruta, tmp_path):
    marcador.publicar("7", marca(), predicciones())
    cortado = shutil.copytree(ruta.parent, tmp_path / "cortado") / ruta.name  # como si se fuera la luz
    marcador.close()
    assert resumen(cortado) == resumen(ruta) == [(600, {2000})]
    assert cortado.with_name(f"{ruta.name}-wal").exists()  # la página solo lee: lo que quedó a medias sigue igual


def test_empieza_vacio(marcador, ruta):
    marcador.publicar("7", marca(), predicciones())
    with closing(Marcador(ruta)):
        assert leer(ruta) == []
