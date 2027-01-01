"""Lo que se enseña de cada campeón: tres objetos, su probabilidad y el oro que falta."""

import duckdb
import numpy as np
import pytest
from simulacion import (
    CATALOGO,
    CUCHILLA,
    FILO,
    MANAMUNE,
    MANDOBLE,
    MARTILLO,
    RELOJ,
    compra,
    eventos_al_azar,
    guardar_modelo,
    leida,
    partida,
    procesar_partidas,
)

from item_race import casos, modelo, tablas, timeline
from item_race.baseline import ELEGIDOS, Cuenta, ajustar
from item_race.estado import PUESTOS
from item_race.prediccion import CANDIDATOS, predecir

BASELINE = ajustar(
    [
        Cuenta(f"Campeón {jugador}", rol, 0, objeto, False, veces)
        for jugador, (_, rol) in enumerate(PUESTOS, start=1)
        for objeto, veces in ((FILO, 60), (RELOJ, 30), (CUCHILLA, 10))
    ],
    CATALOGO,
    ELEGIDOS,
)


def predecir_al_primero(*eventos, oro=100):
    """Qué se enseña en el minuto 10 del jugador 1, que es el superior azul."""
    leidos = leida(*eventos, minutos=10)
    for marco in leidos.timeline.info.frames:
        marco.jugadores[1].actual = oro
    predicciones = predecir(timeline.interpretar(leidos, CATALOGO), CATALOGO, BASELINE)
    assert [(p.lado, p.rol) for p in predicciones] == list(PUESTOS)
    return predicciones[0]


def test_los_tres_mas_probables_con_el_oro_que_falta():
    prediccion = predecir_al_primero(compra(300_000, MANDOBLE), oro=700)
    assert prediccion.campeon == "Campeón 1"
    assert [c.objeto.nombre for c in prediccion.candidatos] == ["Filo", "Reloj", "Cuchilla"]
    # El Mandoble, de 1300, solo sirve para el Filo.
    assert [c.oro_restante for c in prediccion.candidatos] == [3500 - 1300 - 700, 3250 - 700, 3000 - 700]
    probabilidades = [c.probabilidad for c in prediccion.candidatos]
    assert probabilidades == sorted(probabilidades, reverse=True)
    assert sum(probabilidades) == pytest.approx(1, abs=0.01)


def test_si_le_sobra_oro_no_le_falta_nada():
    filo = predecir_al_primero(compra(300_000, MANDOBLE), oro=2500).candidatos[0]
    assert (filo.objeto.nombre, filo.oro_restante) == ("Filo", 0)


def test_no_ofrece_lo_que_ya_tiene():
    prediccion = predecir_al_primero(compra(300_000, FILO), compra(400_000, RELOJ), compra(500_000, MARTILLO))
    assert {c.objeto.id for c in prediccion.candidatos} == {CUCHILLA, MANAMUNE}  # no quedan tres


@pytest.mark.parametrize("cual", ["baseline", "modelo"])
def test_da_las_mismas_probabilidades_que_se_evaluan(tmp_path, cual):
    """La evaluación parte de las tablas y el directo, de la partida: no pueden decir cosas distintas."""
    eventos = eventos_al_azar(3)
    origen = procesar_partidas(tmp_path, [("16.24", partida(eventos))])
    if cual == "baseline":
        predictor = BASELINE
    else:
        otras = [("16.24", partida(eventos_al_azar(semilla))) for semilla in range(10, 16)]
        guardar_modelo(tmp_path / "modelos", procesar_partidas(tmp_path / "otras", otras))
        predictor, _ = modelo.cargar(tmp_path / "modelos")
    with duckdb.connect() as bd:
        medidos = casos.cargar(bd, tablas.abrir(bd, origen), CATALOGO)
        filas = bd.execute(
            """SELECT ms, lado, rol FROM features
            WHERE siguiente IS NOT NULL AND NOT list_contains(objetos, siguiente)
            ORDER BY lado, rol, ms"""
        ).fetchall()
    evaluadas = predictor.probabilidades(medidos)

    entera = timeline.interpretar(leida(*eventos), CATALOGO)
    en_directo = {
        (ms, prediccion.lado, prediccion.rol): [c.probabilidad for c in prediccion.candidatos]
        for ms in {ms for ms, _, _ in filas}
        for prediccion in predecir(entera.hasta(ms), CATALOGO, predictor)
    }
    assert len(filas) > 50
    for fila, probabilidades in zip(filas, evaluadas, strict=True):
        mejores = np.sort(probabilidades[probabilidades > 0])[::-1][:CANDIDATOS]
        assert en_directo[fila] == pytest.approx(mejores.tolist(), rel=1e-5)
