"""El siguiente objeto sale de los que se completan de verdad."""

import pytest
from simulacion import CATALOGO, CUCHILLA, FILO, MARTILLO, RELOJ, anulacion, compra, leida, venta

from item_race.estado import Compra
from item_race.etiquetas import siguiente
from item_race.timeline import interpretar


def de_top(ms, *eventos):
    """El siguiente objeto del jugador 1 a partir de ese momento."""
    return siguiente(interpretar(leida(*eventos), CATALOGO), ("A", "TOP"), ms)


def test_que_viene_despues_de_cada_instante():
    eventos = [compra(400_000, FILO), compra(480_000, CUCHILLA)]
    assert de_top(0, *eventos) == Compra(400_000, FILO)
    assert de_top(420_000, *eventos) == Compra(480_000, CUCHILLA)
    # Un instante recoge lo anterior: en el minuto 8 aún no se ve lo que se compra justo entonces.
    assert de_top(480_000, *eventos) == Compra(480_000, CUCHILLA)
    assert de_top(480_001, *eventos) is None


@pytest.mark.parametrize(
    ("ms", "eventos", "esperado"),
    [
        pytest.param(0, [], None, id="nadie completa nada"),
        pytest.param(0, [compra(400_000, MARTILLO)], None, id="un componente no cuenta"),
        pytest.param(
            0,
            [compra(400_000, FILO), anulacion(405_000, compra=FILO), compra(500_000, RELOJ)],
            Compra(500_000, RELOJ),
            id="lo anulado no cuenta",
        ),
        pytest.param(
            420_000,
            [compra(400_000, FILO), venta(450_000, FILO), compra(500_000, FILO)],
            Compra(500_000, FILO),
            id="volver a comprar lo vendido cuenta otra vez",
        ),
        pytest.param(0, [compra(400_000, FILO, 6), compra(410_000, FILO, 2)], None, id="los de otros no influyen"),
    ],
)
def test_que_cuenta_como_siguiente(ms, eventos, esperado):
    assert de_top(ms, *eventos) == esperado
