from datetime import UTC, datetime

import pytest

from item_race.parches import ParcheDesconocido, numero_de_cliente, ventana


@pytest.mark.parametrize(
    ("parche", "numero"),
    [
        ("16.24", "16.24"),
        ("16.24.846.9498", "16.24"),  # como lo da Riot en cada partida
        ("26.24", "16.24"),  # como lo anuncia Riot
        ("27.01", "17.1"),
        ("16.2", "16.2"),
    ],
)
def test_reconoce_las_formas_de_escribir_un_parche(parche, numero):
    assert numero_de_cliente(parche) == numero


@pytest.mark.parametrize("texto", ["último", "../16.24", "16", "16.2a", ""])
def test_rechaza_lo_que_no_es_un_parche(texto):
    with pytest.raises(ParcheDesconocido):
        numero_de_cliente(texto)


def test_un_parche_dura_hasta_la_vispera_del_siguiente():
    assert ventana("26.23") == (datetime(2026, 11, 18, 12, tzinfo=UTC), datetime(2026, 12, 9, tzinfo=UTC))


def test_el_ultimo_parche_no_tiene_final():
    desde, hasta = ventana("17.1")
    assert desde == datetime(2027, 1, 7, 12, tzinfo=UTC)
    assert hasta.year == 9999


def test_avisa_si_falta_la_fecha():
    with pytest.raises(ParcheDesconocido, match=r"16\.3 en parches\.py"):
        ventana("16.3")
