"""La evaluación completa, con las tablas de tres parches simulados."""

import os
import sys

import duckdb
import numpy as np
import pytest
from simulacion import (
    ARBOLES_DE_PRUEBA,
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

from item_race import casos, evaluacion, informe, modelo, tablas
from item_race.bloques import repartir
from item_race.experimentos import registrar
from item_race.informe import generar

HORA = 60 * MINUTO
PRINCIPIO = 1_793_620_800_000  # 2 de noviembre de 2026
PARCHES = ("16.22", "16.23", "16.24")
POR_PARCHE = 8


@pytest.fixture(scope="module", autouse=True)
def simulado():
    with pytest.MonkeyPatch.context() as parche:
        parche.setattr(tablas.catalogos, "cargar", lambda parche: CATALOGO)
        parche.setattr(modelo, "ARBOLES", ARBOLES_DE_PRUEBA)
        parche.setattr(evaluacion, "ARBOLES", (5, 30))
        parche.setattr(informe, "ARBOLES", (5, 30))
        parche.setattr(evaluacion, "PESOS_DEL_MODELO", (2, 4))
        parche.setattr(evaluacion, "NO_VISTOS", 2)  # solo hay cuatro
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


def evaluar(parche, carpeta):
    return evaluacion.evaluar(parche, carpeta, avisar=lambda _: None)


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
    resultado = evaluar("26.24", crear_tablas(tmp_path, costumbre))
    assert [len(bloque) for bloque in resultado.bloques] == [10, 2, 4, 4, 4]
    for grupo in (*resultado.general, resultado.sin_rivales, resultado.sin_el_parche):
        assert (grupo.compras, grupo.resumen.primero.valor) == (4 * 10, pytest.approx(0.9))
    for n in range(2):  # el modelo y el baseline
        aciertos = {rol: pareja[n].resumen.primero.valor for rol, pareja in resultado.por_rol.items()}
        assert aciertos == pytest.approx({"TOP": 0.5, "JUNGLE": 1, "MIDDLE": 1, "BOTTOM": 1, "UTILITY": 1})
    assert resultado.por_parche["16.23"].resumen.primero.valor == pytest.approx(1)
    # Del minuto 0 al 20 y diez jugadores. Desde el 11 ya no completan nada.
    assert resultado.recuento == (4 * 21 * 10, 4 * 10 * 10, 4)


def test_distingue_el_primer_objeto_del_segundo(tmp_path):
    """Todos completan antes el Reloj que Manamune. Si se contaran juntos, no sabría cuál va primero."""

    def eventos(parche, orden):
        return [
            compra(minuto * MINUTO + jugador, objeto, jugador)
            for minuto, objeto in ((5, RELOJ), (12, MANAMUNE))
            for jugador in range(1, 11)
        ]

    for grupo in evaluar("16.24", crear_tablas(tmp_path, eventos)).general:
        assert (grupo.compras, grupo.resumen.primero.valor) == (4 * 10 * 2, pytest.approx(1))


def test_nunca_mide_con_partidas_con_las_que_ha_entrenado(al_azar, monkeypatch):
    pasos = []
    contar, cargar, entrenar = evaluacion.contar, casos.cargar, modelo.entrenar

    def al_contar(bd, partidas, actual):
        pasos.append(("aprende", partidas))
        return contar(bd, partidas, actual)

    def al_entrenar(bd, partidas, *resto, **opciones):
        pasos.append(("aprende", partidas))
        return entrenar(bd, partidas, *resto, **opciones)

    def al_cargar(bd, bloque, catalogo, por_compra=None):
        if por_compra != modelo.POR_COMPRA or bloque in (bloques.seleccion, bloques.calibracion):
            pasos.append(("mide", bloque))
        return cargar(bd, bloque, catalogo, por_compra)

    with duckdb.connect() as bd:
        bloques = repartir(tablas.abrir(bd, al_azar), "16.24")
    monkeypatch.setattr(evaluacion, "contar", al_contar)
    monkeypatch.setattr(modelo, "entrenar", al_entrenar)
    monkeypatch.setattr(casos, "cargar", al_cargar)
    evaluar("16.24", al_azar)

    prueba = pasos.index(("mide", bloques.prueba))
    para_elegir = [partidas for paso, partidas in pasos[:prueba] if paso == "aprende"]
    para_medir = [partidas for paso, partidas in pasos[prueba:] if paso == "aprende"]
    assert [partidas for paso, partidas in pasos if paso == "mide"] == [
        bloques.calibracion,
        bloques.seleccion,
        bloques.seleccion,
        bloques.calibracion,
        bloques.prueba,
    ]
    assert all(partidas == bloques.ajuste for partidas in para_elegir)
    anteriores = [*bloques.ajuste, *bloques.seleccion, *bloques.calibracion]
    assert {tuple(partidas) for partidas in para_medir} == {
        tuple(anteriores),
        tuple(anteriores + bloques.reajuste),
    }
    assert max(anteriores + bloques.reajuste).fecha < min(bloques.prueba).fecha


def test_los_objetos_que_no_ha_visto_no_estan_en_el_entrenamiento(al_azar, monkeypatch):
    sin = []
    entrenar = modelo.entrenar

    def al_entrenar(*resto, sin_objetos=(), **opciones):
        entrenado = entrenar(*resto, sin_objetos=sin_objetos, **opciones)
        sin.append((list(sin_objetos), np.flatnonzero(~entrenado.frecuencias.vistos).tolist()))
        return entrenado

    monkeypatch.setattr(modelo, "entrenar", al_entrenar)
    resultado = evaluar("16.24", al_azar)
    no_vistos = resultado.no_vistos
    quitados = [(pedidos, faltan) for pedidos, faltan in sin if pedidos]
    assert len(quitados) == 2
    assert all(set(pedidos) <= set(faltan) for pedidos, faltan in quitados)
    assert len(no_vistos.objetos) == 2
    compras = {grupo.compras for pareja in (no_vistos.sin_verlos, no_vistos.habiendolos_visto) for grupo in pareja}
    assert len(compras) == 1  # los mismos casos en los cuatro
    assert {grupo.compras for grupo in (*no_vistos.resto, *no_vistos.resto_habiendolos_visto)} == {
        resultado.general.modelo.compras - compras.pop()
    }


def test_lo_que_pasa_en_el_parche_que_se_mide_no_cambia_lo_elegido(al_azar, tmp_path):
    otras = crear_tablas(
        tmp_path,
        lambda parche, orden: eventos_al_azar(PARCHES.index(parche) * 100 + orden + 50 * (parche == "16.24")),
    )
    una, otra = evaluar("16.24", al_azar), evaluar("16.24", otras)
    assert una.general.modelo.resumen.log_loss.valor != otra.general.modelo.resumen.log_loss.valor
    assert (una.pruebas, una.ajustes, una.calibracion) == (otra.pruebas, otra.ajustes, otra.calibracion)
    assert una.ajustes_del_baseline == otra.ajustes_del_baseline


def test_el_parche_actual_siempre_pesa_mas(al_azar):
    resultado = evaluar("16.24", al_azar)
    assert resultado.ajustes.peso > 1
    assert resultado.ajustes_del_baseline.peso > 1
    assert min(ajustes.peso for ajustes in resultado.pruebas) == 1  # se mide como referencia


def test_genera_el_informe_y_repetirlo_da_lo_mismo(al_azar, tmp_path):
    avisos = []
    resultado = generar("16.24", al_azar, tmp_path / "informes", avisos.append)
    fichero = tmp_path / "informes" / "siguiente_objeto_16.24.md"
    texto = fichero.read_text(encoding="utf-8")
    assert avisos[-1] == f"Informe completo en {fichero}"
    assert [linea for linea in texto.splitlines() if linea.startswith("#")] == [
        "# Modelo del siguiente objeto en el parche 16.24",
        "## Resultado",
        "## Cuánto aporta la composición rival",
        "## Con un objeto que no ha visto",
        "## Con un parche recién salido",
        "## Según el momento",
        "## Por rol",
        "## Por parche",
        "## Calibración",
        "## Cómo se ha entrenado",
    ]
    log_loss = next(aviso for aviso in avisos if aviso.startswith("Log loss"))
    assert log_loss.removeprefix("Log loss: ").split(". Con el baseline: ")[0] in texto
    assert "nan" not in texto
    generar("16.24", al_azar, tmp_path / "otros", avisos.append)
    assert (tmp_path / "otros" / fichero.name).read_text(encoding="utf-8") == texto

    mlflow = pytest.importorskip("mlflow")
    assert registrar(resultado, fichero, tmp_path / "mlflow", avisos.append)
    (registro,) = mlflow.search_runs(experiment_names=["siguiente_objeto"], output_format="list")
    assert registro.data.metrics["modelo_log_loss"] == pytest.approx(resultado.general.modelo.resumen.log_loss.valor)
    assert registro.data.params["peso"] == str(resultado.ajustes.peso)
    assert os.environ["MLFLOW_DISABLE_TELEMETRY"] == "true"


def test_sin_mlflow_avisa_y_sigue(al_azar, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "mlflow", None)
    avisos = []
    assert not registrar(evaluar("16.24", al_azar), tmp_path / "informe.md", tmp_path / "mlflow", avisos.append)
    assert "uv sync --group entrenar" in avisos[0]
    assert not (tmp_path / "mlflow").exists()
