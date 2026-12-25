"""Lo que da GRID acaba en el mismo estado que lo que da Riot, aunque solo diga cómo está todo cada 10 segundos."""

import copy
import json
from dataclasses import replace

import pytest
from pydantic import ValidationError
from simulacion import (
    BRAZAL,
    BRAZAL_USADO,
    CAMPEONES,
    CATALOGO,
    CUCHILLA,
    ESPADA,
    FILO,
    MANAMUNE,
    MINUTO,
    MURAMANA,
    POCION,
    ROL_DE,
    anulacion,
    compra,
    en_grid,
    eventos_espaciados,
    foto,
    leida,
    respuesta,
    sin_empezar,
    venta,
)

from item_race import features, snapshots, timeline
from item_race.estado import Compra
from item_race.snapshots import PartidaVista, SerieVista

DIEZ_SEGUNDOS = 10_000 / MINUTO  # lo que pasa entre dos respuestas, en minutos


def interpretar(fotos):
    vistas = [PartidaVista.model_validate(una) for una in fotos]
    return snapshots.interpretar(vistas, ROL_DE, CATALOGO, CAMPEONES)


def jugador_1(*inventarios, cada=10_000):
    """Cómo se ve al jugador 1 en cada respuesta, si va llevando esos objetos."""
    partida = interpretar(foto(n * cada, {1: objetos}) for n, objetos in enumerate(inventarios))
    return [instante.jugadores["A", "TOP"] for instante in partida.instantes]


@pytest.mark.parametrize("semilla", range(8))
def test_la_misma_partida_da_las_mismas_features_en_los_dos_formatos(semilla):
    """Solo cambia el momento de la última compra, que en GRID se sabe con 10 segundos de margen."""
    eventos = eventos_espaciados(semilla)
    de_riot = timeline.interpretar(leida(*eventos), CATALOGO)
    de_grid = interpretar(en_grid(eventos))
    comparados = 0
    for minuto in range(21):
        filas = [features.calcular(partida.hasta(minuto * MINUTO), CATALOGO) for partida in (de_riot, de_grid)]
        for una, otra in zip(*filas, strict=True):
            tarde = una.pop("desde_ultimo") - otra.pop("desde_ultimo")
            assert una == otra
            assert -1e-9 <= tarde <= DIEZ_SEGUNDOS
            comparados += una["completados"] > 0
    assert comparados > 50


@pytest.mark.parametrize("semilla", range(3))
def test_lo_que_llega_despues_no_cambia_lo_anterior(semilla):
    fotos = en_grid(eventos_espaciados(semilla), minutos=10)
    entera = interpretar(fotos)
    for cuantas, instante in enumerate(entera.instantes, start=1):
        assert interpretar(fotos[:cuantas]) == entera.hasta(instante.ms)


def test_los_objetos_se_reconocen_por_su_nombre():
    con_dos = foto(0, {1: [ESPADA, ESPADA, FILO, POCION], 2: [MANAMUNE, BRAZAL]})
    pilas = {j["id"]: j["inventory"]["items"] for equipo in con_dos["teams"] for j in equipo["players"]}
    nombres = {objeto: CATALOGO.objetos[objeto].nombre for objeto in (MURAMANA, BRAZAL_USADO)}
    assert {"name": "Espada", "quantity": 2} in pilas["j1"]
    assert {pila["name"] for pila in pilas["j2"]} >= set(nombres.values())
    jugadores = interpretar([con_dos]).instantes[0].jugadores
    assert jugadores["A", "TOP"].inventario == (ESPADA, ESPADA, FILO)  # la poción no cuenta
    assert jugadores["A", "JUNGLE"].inventario == (BRAZAL, MANAMUNE)  # los que compró, aunque se hayan transformado


def test_si_dos_objetos_se_llaman_igual_vale_el_que_cuenta():
    otro = replace(CATALOGO.objetos[FILO], id=9999)
    vistas = [PartidaVista.model_validate(foto(0, {1: [FILO]}))]
    partida = snapshots.interpretar(
        vistas, ROL_DE, replace(CATALOGO, objetos=CATALOGO.objetos | {otro.id: otro}), CAMPEONES
    )
    assert partida.instantes[0].jugadores["A", "TOP"].inventario == (FILO,)


def test_cada_uno_en_su_puesto_con_el_campeon_de_riot():
    partida = interpretar([foto(3 * MINUTO)])
    assert partida.campeones["A", "TOP"] == "Campeón 1"
    assert partida.campeones["B", "UTILITY"] == "Campeón 10"
    tirador_rojo = partida.instantes[0].jugadores["B", "BOTTOM"]
    assert (tirador_rojo.oro, tirador_rojo.oro_total, tirador_rojo.experiencia) == (900, 500 + 3 * 390, 3 * 409)


def test_un_objeto_cuenta_si_dura_dos_respuestas():
    vistos = jugador_1([], [FILO], [], [FILO], [FILO], [])
    assert [v.inventario for v in vistos] == [(), (FILO,), (), (FILO,), (FILO,), ()]
    # El primero desaparece enseguida: se anuló. El segundo dura, así que sigue contando aunque lo venda.
    definitivo = (Compra(30_000, FILO),)
    assert [v.completados for v in vistos] == [(), (Compra(10_000, FILO),), (), definitivo, definitivo, definitivo]


def test_perder_uno_no_borra_los_demas():
    vistos = jugador_1([CUCHILLA], [CUCHILLA], [CUCHILLA, FILO, MANAMUNE], [CUCHILLA, MANAMUNE])
    assert vistos[-1].completados == (Compra(0, CUCHILLA), Compra(20_000, MANAMUNE))


def test_una_anulacion_tardia_no_se_distingue_de_una_venta():
    """Riot avisa de que se anula y GRID no: pasa con dos de cada mil objetos completados."""
    eventos = [compra(60_000, FILO), anulacion(85_000, compra=FILO)]
    de_riot = timeline.interpretar(leida(*eventos, minutos=3), CATALOGO)
    de_grid = interpretar(en_grid(eventos, minutos=3))
    finales = [partida.hasta(3 * MINUTO).instantes[-1].jugadores["A", "TOP"] for partida in (de_riot, de_grid)]
    assert [f.inventario for f in finales] == [(), ()]
    assert [[c.objeto for c in f.completados] for f in finales] == [[], [FILO]]


def test_si_se_empieza_tarde_lo_que_ya_tiene_cuenta_desde_entonces():
    eventos = [compra(300_000, FILO), venta(400_000, FILO), compra(500_000, CUCHILLA)]
    tarde = interpretar(en_grid(eventos, minutos=12)[60:])
    jugador = tarde.instantes[0].jugadores["A", "TOP"]
    assert (tarde.instantes[0].ms, jugador.inventario) == (600_000, (CUCHILLA,))
    assert jugador.completados == (Compra(600_000, CUCHILLA),)
    fila = features.calcular(tarde.hasta(600_000), CATALOGO)[0]
    assert (fila["ingresos"], fila["desde_ultimo"]) == (0, 0)


def test_con_el_reloj_parado_vale_lo_ultimo():
    fotos = [foto(0), foto(10_000), foto(10_000, {1: [ESPADA]}), foto(20_000, {1: [ESPADA]})]
    partida = interpretar(fotos)
    assert [i.ms for i in partida.instantes] == [0, 10_000, 20_000]
    assert partida.instantes[1].jugadores["A", "TOP"].inventario == (ESPADA,)


def test_si_se_rehace_una_jugada_se_olvida_lo_que_se_deshizo():
    fotos = [foto(0), foto(10_000), foto(20_000, {1: [FILO]}), foto(30_000, {1: [FILO]}), foto(15_000), foto(25_000)]
    partida = interpretar(fotos)
    assert [i.ms for i in partida.instantes] == [0, 10_000, 15_000, 25_000]
    assert partida.instantes[-1].jugadores["A", "TOP"].completados == ()


def test_cuenta_lo_que_no_reconoce():
    vista = PartidaVista.model_validate(foto(0, {1: [ESPADA]}))
    assert snapshots.desconocidos(vista, CATALOGO, CAMPEONES) == 0
    texto = json.dumps(foto(0, {1: [ESPADA]}), ensure_ascii=False)
    rara = json.loads(texto.replace("Espada", "Lanza").replace("El Campeón 3", "Nuevo"))
    vista = PartidaVista.model_validate(rara)
    assert snapshots.desconocidos(vista, CATALOGO, CAMPEONES) == 2
    partida = interpretar([rara])
    assert partida.instantes[0].jugadores["A", "TOP"].inventario == ()
    assert partida.campeones["A", "MIDDLE"] == "Nuevo"  # el baseline le aplica lo habitual en su rol


def leer(datos):
    return SerieVista.model_validate_json(json.dumps(datos))


def test_encuentra_la_partida_en_juego():
    jugada = leer(respuesta(foto(terminada=True), foto(60_000, numero=2), sin_empezar(3))).en_juego
    assert jugada is not None
    assert (jugada.numero, jugada.segundos, jugada.parche) == (2, 60, "16.24")
    sin_cerrar = leer(respuesta(foto(), foto(numero=2))).en_juego
    assert sin_cerrar and sin_cerrar.numero == 2  # si la anterior sigue abierta, vale la última
    assert leer(respuesta(foto(terminada=True), sin_empezar())).en_juego is None
    assert leer(respuesta()).en_juego is None


def test_las_acabadas_van_de_la_mas_reciente_a_la_mas_antigua():
    serie = leer(respuesta(foto(terminada=True), foto(numero=2, terminada=True), foto(numero=3)))
    assert [partida.numero for partida in serie.acabadas] == [2, 1]


def test_no_cuenta_a_los_suplentes():
    con_suplente = foto()
    suplente = copy.deepcopy(con_suplente["teams"][0]["players"][0])
    con_suplente["teams"][0]["players"].insert(0, suplente | {"id": "j11", "participationStatus": "inactive"})
    assert interpretar([con_suplente]) == interpretar([foto()])


def quitar_reloj(partida):
    del partida["clock"]


def quitar_un_jugador(partida):
    del partida["teams"][0]["players"][0]


def poner_dos_azules(partida):
    partida["teams"][0]["side"] = "blue"


def poner_texto_en_el_oro(partida):
    partida["teams"][0]["players"][0]["money"] = "secreto"


@pytest.mark.parametrize(
    ("estropear", "campo"),
    [
        (quitar_reloj, "clock.currentSeconds"),
        (quitar_un_jugador, "no son dos equipos de cinco"),
        (poner_dos_azules, "no son dos equipos de cinco"),
        (poner_texto_en_el_oro, "teams.0.players.0.money"),
    ],
)
def test_lo_que_no_se_entiende_da_un_error_que_no_muestra_valores(estropear, campo):
    mala = foto()
    estropear(mala)
    with pytest.raises(ValidationError) as error:
        _ = leer(respuesta(mala)).en_juego
    assert campo in str(error.value)
    assert not any(valor in str(error.value) for valor in ("secreto", "Campeón", "Equipo", "j10", "16.24"))
