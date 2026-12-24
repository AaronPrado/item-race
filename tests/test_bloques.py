"""Ninguna partida cae en dos bloques, y los bloques no se solapan en el tiempo."""

import random
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest

from item_race.bloques import BloquesSolapados, Inicio, PartidasInsuficientes, repartir

PARCHES = ("16.21", "16.22", "16.23", "16.24", "17.1")
PRINCIPIO = datetime(2026, 10, 21, tzinfo=UTC)
DURACION = 14 * 24 * 3600  # segundos que dura cada parche


def inicio(parche, segundo, partida=None):
    fecha = PRINCIPIO + timedelta(seconds=PARCHES.index(parche) * DURACION + segundo)
    return Inicio(fecha, partida or f"{parche}_{segundo}", parche)


def al_azar(semilla):
    """Partidas de cinco parches seguidos, desordenadas. Los identificadores no siguen el orden de las fechas."""
    azar = random.Random(semilla)
    partidas = [
        inicio(parche, segundo, f"EUW1_{azar.randrange(10**9)}")
        for parche in PARCHES
        for segundo in azar.sample(range(DURACION), azar.randrange(4, 60))
    ]
    azar.shuffle(partidas)
    return partidas


@pytest.mark.parametrize("semilla", range(20))
def test_cada_partida_cae_en_un_solo_bloque(semilla):
    partidas = al_azar(semilla)
    repartidas = [partida for bloque in repartir(partidas, "16.24") for partida in bloque]
    assert sorted(repartidas) == sorted(p for p in partidas if p.parche != "17.1")


@pytest.mark.parametrize("semilla", range(20))
def test_los_bloques_no_se_solapan_en_el_tiempo(semilla):
    for antes, despues in pairwise(repartir(al_azar(semilla), "16.24")):
        assert max(partida.fecha for partida in antes) < min(partida.fecha for partida in despues)


def test_que_lleva_cada_bloque():
    cuantas = {"16.21": 3, "16.22": 2, "16.23": 8, "16.24": 6, "17.1": 5}
    partidas = [inicio(parche, segundo) for parche, total in cuantas.items() for segundo in range(total)]
    bloques = repartir(reversed(partidas), "16.24")
    assert {nombre: [p.partida for p in bloque] for nombre, bloque in bloques._asdict().items()} == {
        "ajuste": ["16.21_0", "16.21_1", "16.21_2", "16.22_0", "16.22_1", "16.23_0", "16.23_1"],
        "seleccion": ["16.23_2", "16.23_3"],
        "calibracion": ["16.23_4", "16.23_5", "16.23_6", "16.23_7"],
        "reajuste": ["16.24_0", "16.24_1", "16.24_2"],
        "prueba": ["16.24_3", "16.24_4", "16.24_5"],
    }


def test_con_un_parche_nuevo_los_bloques_avanzan_uno():
    partidas = [inicio(parche, segundo) for parche in PARCHES for segundo in range(8)]
    bloques = repartir(partidas, "17.1")
    assert [{p.parche for p in bloque} for bloque in bloques[1:]] == [{"16.24"}, {"16.24"}, {"17.1"}, {"17.1"}]


def test_avisa_si_dos_parches_se_solapan():
    partidas = [inicio(parche, segundo) for parche in PARCHES for segundo in range(8)]
    tardia = Inicio(inicio("16.24", 3).fecha, "tardía", "16.23")
    with pytest.raises(BloquesSolapados, match=r"16\.24_0 es anterior a tardía"):
        repartir([*partidas, tardia], "16.24")


@pytest.mark.parametrize(
    ("cuantas", "mensaje"),
    [
        pytest.param({}, "y de alguno anterior", id="no hay tablas"),
        pytest.param({"16.23": 8}, "y de alguno anterior", id="falta el parche"),
        pytest.param({"16.24": 8, "17.1": 8}, "y de alguno anterior", id="no hay anteriores"),
        pytest.param({"16.23": 3, "16.24": 8}, "algún bloque queda vacío", id="no llega para todos los bloques"),
    ],
)
def test_avisa_si_faltan_partidas(cuantas, mensaje):
    with pytest.raises(PartidasInsuficientes, match=mensaje):
        repartir([inicio(parche, n) for parche, total in cuantas.items() for n in range(total)], "16.24")
