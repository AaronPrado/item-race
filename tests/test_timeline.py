"""El inventario se reconstruye con las compras, ventas y anulaciones, también en los casos en que Riot engaña."""

import pytest
from simulacion import (
    BOTAS,
    BRAZAL,
    BRAZAL_USADO,
    CATALOGO,
    CUCHILLA,
    DAGA,
    ESPADA,
    FILO,
    GREBAS,
    MANAMUNE,
    MANDOBLE,
    MARTILLO,
    MINUTO,
    MURAMANA,
    PICO,
    POCION,
    RELOJ,
    SUPERVISOR,
    TELA,
    TOMO,
    VARA,
    anulacion,
    compra,
    destruido,
    leida,
    venta,
)

from item_race.estado import ROLES, Compra
from item_race.timeline import RolesIncompletos, interpretar, inventarios_correctos


def jugador_1(*eventos, minuto=20):
    partida = interpretar(leida(*eventos), CATALOGO)
    return partida.instantes[minuto].jugadores["A", "TOP"]


@pytest.mark.parametrize(
    ("eventos", "inventario", "completados"),
    [
        pytest.param([compra(1, ESPADA), compra(2, ESPADA)], [ESPADA, ESPADA], [], id="dos iguales"),
        pytest.param([compra(1, MANDOBLE), compra(2, PICO), compra(3, FILO)], [FILO], [FILO], id="gasta componentes"),
        pytest.param(
            [compra(1, ESPADA), compra(2, ESPADA), compra(3, ESPADA), compra(4, CUCHILLA)],
            [ESPADA, CUCHILLA],
            [CUCHILLA],
            id="si falta el martillo, gasta las dos espadas que lo forman",
        ),
        pytest.param([compra(1, DAGA), compra(2, BOTAS), compra(3, GREBAS)], [], [], id="las botas gastan la daga"),
        pytest.param([compra(1, POCION), compra(2, SUPERVISOR)], [], [], id="lo que no cuenta no sale"),
        pytest.param([compra(1, 999_999)], [], [], id="lo que no está en el catálogo se ignora"),
        pytest.param([compra(1, FILO), venta(2, FILO)], [], [FILO], id="lo vendido ya contó"),
        pytest.param(
            [compra(1, FILO), venta(2, FILO), anulacion(3, venta=FILO)], [FILO], [FILO], id="anular una venta"
        ),
        pytest.param(
            [compra(1, MANDOBLE), compra(2, FILO), anulacion(3, compra=FILO)],
            [MANDOBLE],
            [],
            id="anular una compra devuelve los componentes",
        ),
        pytest.param(
            [compra(1, DAGA), compra(2, GREBAS), anulacion(3)], [DAGA], [], id="sin decir qué se anula, la última"
        ),
        pytest.param(
            [compra(1, FILO), compra(2, SUPERVISOR), anulacion(3, compra=FILO)], [], [], id="anular la penúltima"
        ),
        pytest.param([compra(1, ESPADA), anulacion(2, compra=FILO)], [ESPADA], [], id="anular lo que no se compró"),
        pytest.param([anulacion(1)], [], [], id="anular sin haber comprado"),
        pytest.param(
            [compra(1, MANAMUNE), destruido(2, MANAMUNE)], [MANAMUNE], [MANAMUNE], id="se transforma y lo conserva"
        ),
        pytest.param([compra(1, MANAMUNE), venta(2, MURAMANA)], [], [MANAMUNE], id="vender el transformado"),
        pytest.param(
            [compra(1, FILO), destruido(2, FILO), destruido(3, RELOJ)], [FILO], [FILO], id="Viego posee a un rival"
        ),
        pytest.param(
            [compra(1, VARA), compra(2, BRAZAL), destruido(3, BRAZAL), destruido(4, BRAZAL_USADO), compra(4, RELOJ)],
            [RELOJ],
            [RELOJ],
            id="el brazal usado sirve de componente",
        ),
        pytest.param([compra(1, BRAZAL), venta(2, BRAZAL_USADO)], [], [], id="vender el brazal usado"),
        pytest.param(
            [compra(1, TOMO), compra(1, TOMO), destruido(1, TELA), compra(1, TELA)],
            [TELA, TOMO, TOMO],
            [],
            id="varias compras a la vez",
        ),
    ],
)
def test_reconstruye_el_inventario(eventos, inventario, completados):
    jugador = jugador_1(*eventos)
    assert sorted(jugador.inventario) == sorted(inventario)
    assert [c.objeto for c in jugador.completados] == completados


def test_cada_instante_ve_solo_lo_anterior():
    """Lo anulado después se ve mientras tanto, y lo que ocurre justo en un marco sale en el siguiente."""
    eventos = [
        compra(30_000, MARTILLO),
        compra(MINUTO - 1, FILO),
        anulacion(MINUTO + 5, compra=FILO),
        compra(2 * MINUTO, FILO),
    ]
    vistos = [jugador_1(*eventos, minuto=n) for n in range(4)]
    assert [v.inventario for v in vistos] == [(), (FILO, MARTILLO), (MARTILLO,), (FILO, MARTILLO)]
    assert [v.completados for v in vistos] == [(), (Compra(MINUTO - 1, FILO),), (), (Compra(2 * MINUTO, FILO),)]


def test_lee_quien_es_cada_uno_y_su_oro():
    partida = interpretar(leida(minutos=3), CATALOGO)
    assert partida.campeones["A", "TOP"] == "Campeón 1"
    assert partida.campeones["B", "UTILITY"] == "Campeón 10"
    assert [i.ms for i in partida.instantes] == [0, MINUTO, 2 * MINUTO, 3 * MINUTO, 3 * MINUTO + 30_000]
    tirador_rojo = partida.instantes[2].jugadores["B", "BOTTOM"]
    assert (tirador_rojo.oro, tirador_rojo.oro_total, tirador_rojo.experiencia) == (900, 500 + 2 * 390, 2 * 409)


@pytest.mark.parametrize("quinto", ["BOTTOM", ""])
def test_sin_un_jugador_por_rol_no_se_puede_usar(quinto):
    with pytest.raises(RolesIncompletos):
        interpretar(leida(roles=[*ROLES[:4], quinto]), CATALOGO)


def test_compara_el_inventario_final_con_el_de_riot():
    eventos = [compra(1, MANAMUNE), compra(2, ESPADA), compra(3, POCION), compra(4, FILO, jugador=2)]
    descargada = leida(*eventos, finales={1: [MURAMANA, ESPADA, BOTAS], 2: [CUCHILLA]})
    partida = interpretar(descargada, CATALOGO)
    assert inventarios_correctos(descargada, partida, CATALOGO) == 9  # todos menos el 2
