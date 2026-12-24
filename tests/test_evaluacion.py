"""La evaluación completa, con las tablas de tres parches simulados."""

import pytest
from simulacion import (
    CATALOGO,
    CUCHILLA,
    FILO,
    MANAMUNE,
    MINUTO,
    RELOJ,
    anulacion,
    compra,
    descargar,
    eventos_al_azar,
    partida,
)

from item_race import casos, evaluacion, tablas
from item_race.evaluacion import evaluar
from item_race.informe import generar

HORA = 60 * MINUTO
PRINCIPIO = 1_793_620_800_000  # 2 de noviembre de 2026
PARCHES = ("16.22", "16.23", "16.24")
POR_PARCHE = 8


@pytest.fixture(scope="module", autouse=True)
def simulado():
    with pytest.MonkeyPatch.context() as parche:
        parche.setattr(tablas.catalogos, "cargar", lambda parche: CATALOGO)
        parche.setattr(tablas, "INVENTARIOS_CORRECTOS", 0)  # aquí no se comprueba la reconstrucción
        yield


def crear_tablas(carpeta, eventos):
    """Ocho partidas por parche, una cada hora. `eventos` dice lo que pasa en cada una."""
    for n in range(len(PARCHES) * POR_PARCHE):
        parche, orden = PARCHES[n // POR_PARCHE], n % POR_PARCHE
        descargar(
            carpeta / "crudas",
            f"EUW1_{n:02}",
            partida(eventos(parche, orden)),
            parche=parche,
            inicio=PRINCIPIO + (n // POR_PARCHE) * 14 * 24 * HORA + orden * HORA,
        )
    tablas.procesar(PARCHES, carpeta / "crudas", carpeta / "tablas", avisar=lambda _: None)
    return carpeta / "tablas"


@pytest.fixture(scope="module")
def al_azar(tmp_path_factory):
    return crear_tablas(
        tmp_path_factory.mktemp("azar"), lambda parche, orden: eventos_al_azar(PARCHES.index(parche) * 100 + orden)
    )


def costumbre(parche, orden):
    """Cada jugador completa siempre lo mismo, en el minuto 10. En las partidas de prueba, dos hacen otra cosa."""
    propios = (MANAMUNE, FILO, CUCHILLA, RELOJ)
    objetos = {jugador: propios[jugador % 4] for jugador in range(1, 11)}
    if parche == "16.24" and orden >= POR_PARCHE // 2:
        objetos[1] = RELOJ  # nunca lo había completado
        repetido = [compra(590_000, objetos[2], 2), anulacion(610_000, compra=objetos[2], jugador=2)]
    else:
        repetido = []
    return [*repetido, *(compra(620_000 + jugador, objeto, jugador) for jugador, objeto in objetos.items())]


def test_mide_solo_la_segunda_mitad_del_parche(tmp_path):
    evaluacion = evaluar("26.24", crear_tablas(tmp_path, costumbre))
    assert [len(bloque) for bloque in evaluacion.bloques] == [10, 2, 4, 4, 4]
    for grupo in (evaluacion.con_el_parche, evaluacion.sin_el_parche):
        assert (grupo.compras, grupo.resumen.primero.valor) == (4 * 10, pytest.approx(0.9))
    aciertos = {rol: grupo.resumen.primero.valor for rol, grupo in evaluacion.por_rol.items()}
    assert aciertos == pytest.approx({"TOP": 0.5, "JUNGLE": 1, "MIDDLE": 1, "BOTTOM": 1, "UTILITY": 1})
    assert evaluacion.por_parche["16.23"].resumen.primero.valor == pytest.approx(1)
    # Del minuto 0 al 20 y diez jugadores. Desde el 11 ya no completan nada.
    assert evaluacion.recuento == (4 * 21 * 10, 4 * 10 * 10, 4)


def test_distingue_el_primer_objeto_del_segundo(tmp_path):
    """Todos completan antes el Reloj que Manamune. Si se contaran juntos, no sabría cuál va primero."""

    def eventos(parche, orden):
        return [
            compra(minuto * MINUTO + jugador, objeto, jugador)
            for minuto, objeto in ((5, RELOJ), (12, MANAMUNE))
            for jugador in range(1, 11)
        ]

    grupo = evaluar("16.24", crear_tablas(tmp_path, eventos)).con_el_parche
    assert (grupo.compras, grupo.resumen.primero.valor) == (4 * 10 * 2, pytest.approx(1))


def test_nunca_mide_con_partidas_que_ya_ha_contado(al_azar, monkeypatch):
    contadas, medidas = [], []
    contar, cargar = evaluacion._contar, casos.cargar

    def al_contar(bd, partidas, actual):
        contadas.append(partidas)
        return contar(bd, partidas, actual)

    def al_cargar(bd, bloque, catalogo):
        medidas.append(bloque)
        return cargar(bd, bloque, catalogo)

    monkeypatch.setattr(evaluacion, "_contar", al_contar)
    monkeypatch.setattr(casos, "cargar", al_cargar)
    bloques = evaluar("16.24", al_azar).bloques

    assert medidas == [bloques.seleccion, bloques.calibracion, bloques.prueba]
    para_elegir, con_el_parche, sin_el_parche = contadas
    for contada, medida in (
        (para_elegir, bloques.seleccion),
        (para_elegir, bloques.calibracion),
        (con_el_parche, bloques.prueba),
        (sin_el_parche, bloques.prueba),
    ):
        assert max(contada).fecha < min(medida).fecha
    assert {inicio.parche for inicio in con_el_parche} == set(PARCHES)
    assert {inicio.parche for inicio in sin_el_parche} == set(PARCHES[:-1])


def test_lo_que_pasa_en_el_parche_que_se_mide_no_cambia_lo_elegido(al_azar, tmp_path):
    otras = crear_tablas(
        tmp_path,
        lambda parche, orden: eventos_al_azar(PARCHES.index(parche) * 100 + orden + 50 * (parche == "16.24")),
    )
    una, otra = evaluar("16.24", al_azar), evaluar("16.24", otras)
    assert una.con_el_parche.resumen.log_loss.valor != otra.con_el_parche.resumen.log_loss.valor
    assert (una.pruebas, una.ajustes, una.calibracion) == (otra.pruebas, otra.ajustes, otra.calibracion)


def test_el_parche_actual_siempre_pesa_mas(al_azar):
    resultado = evaluar("16.24", al_azar)
    assert resultado.ajustes.peso > 1
    assert min(ajustes.peso for ajustes in resultado.pruebas) == 1  # se mide como referencia


def test_genera_el_informe_y_repetirlo_da_lo_mismo(al_azar, tmp_path):
    avisos = []
    generar("16.24", al_azar, tmp_path / "informes", avisos.append)
    fichero = tmp_path / "informes" / "baseline_16.24.md"
    informe = fichero.read_text(encoding="utf-8")
    assert avisos[-1] == f"Informe completo en {fichero}"
    assert [linea for linea in informe.splitlines() if linea.startswith("#")] == [
        "# Baseline del siguiente objeto en el parche 16.24",
        "## Resultado",
        "## Según el momento",
        "## Por rol",
        "## Por parche",
        "## Calibración",
        "## Cómo se ha ajustado",
    ]
    assert avisos[0].removeprefix("Log loss: ") in informe
    assert "nan" not in informe
    generar("16.24", al_azar, tmp_path / "otros", avisos.append)
    assert (tmp_path / "otros" / "baseline_16.24.md").read_text(encoding="utf-8") == informe
