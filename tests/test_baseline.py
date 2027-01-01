"""El baseline: frecuencia de cada objeto por lo que ya se lleva puesto en él."""

from dataclasses import replace

import duckdb
import numpy as np
import pytest
from simulacion import CATALOGO, CUCHILLA, FILO, MANAMUNE, RELOJ, crear_tablas, fichero, objeto

from item_race.baseline import SUELO, Ajustes, Cuenta, ajustar, contar, elevar
from item_race.catalogo import interpretar
from item_race.situaciones import Situaciones
from item_race.tablas import abrir

OBJETOS = sorted(CATALOGO.completados)  # Manamune, Filo, Cuchilla y Reloj
SIN_MEZCLA = Ajustes(peso=1, mezcla=1e-9, minimo=0.01)


def predecir(cuentas, *, ajustes=SIN_MEZCLA, quien=("Ana", "TOP"), tiene=(), avance=None, catalogo=CATALOGO):
    """La probabilidad que da a cada objeto en una sola situación."""
    objetos = sorted(catalogo.completados)
    probabilidades = ajustar(cuentas, catalogo, ajustes).probabilidades(
        Situaciones(
            quienes=[quien],
            tiene=np.array([[objeto in tiene for objeto in objetos]]),
            avance=np.array([[(avance or {}).get(objeto, 0) for objeto in objetos]], np.float32),
            propias=np.zeros((1, 3)),  # ni esto ni los rivales le sirven al baseline
            rivales=np.array([["Berta"] * 5]),
        )
    )
    return dict(zip(objetos, probabilidades[0].tolist(), strict=True))


def de_ana(veces, *, anteriores=0, actual=False, rol="TOP", campeon="Ana"):
    return [Cuenta(campeon, rol, anteriores, objeto, actual, n) for objeto, n in veces.items()]


def catalogo_de(*objetos):
    """Un catálogo con esos objetos completados, que se hacen todos con la misma pieza."""
    completados = {str(numero): objeto(f"Objeto {numero}", 3000, de=[1]) for numero in objetos}
    return interpretar(fichero({"1": objeto("Pieza", 1000, a=objetos)} | completados))


def test_sin_componentes_es_la_frecuencia_del_campeon_en_su_rol():
    cuentas = [
        *de_ana({FILO: 6, RELOJ: 2}),
        *de_ana({CUCHILLA: 50}, rol="MIDDLE"),
        *de_ana({CUCHILLA: 50}, campeon="Berta"),
    ]
    assert predecir(cuentas) == pytest.approx({MANAMUNE: 0, FILO: 0.75, CUCHILLA: 0, RELOJ: 0.25}, abs=1e-6)


def test_cuenta_por_separado_el_primero_el_segundo_el_tercero_y_los_demas():
    a, b, c, d, e, f = objetos = range(101, 107)
    cuentas = [
        *de_ana({a: 9, f: 1}),
        *de_ana({b: 8, f: 2}, anteriores=1),
        *de_ana({c: 7, f: 3}, anteriores=2),
        *de_ana({d: 4, f: 1}, anteriores=3),
        *de_ana({d: 2, f: 3}, anteriores=5),
    ]
    inventarios = ([], [a], [a, b], [a, b, c], [a, b, c, e])
    de_f = [predecir(cuentas, tiene=tiene, catalogo=catalogo_de(*objetos))[f] for tiene in inventarios]
    assert de_f == pytest.approx([0.1, 0.2, 0.3, 0.4, 0.4])


def test_multiplica_por_la_parte_del_precio_que_ya_tiene():
    probabilidades = predecir(de_ana({FILO: 6, RELOJ: 2}), avance={RELOJ: 1625})
    # El Reloj lleva la mitad de su precio y el Filo, que está sin empezar, el mínimo.
    assert probabilidades[RELOJ] / probabilidades[FILO] == pytest.approx((2 * 0.5) / (6 * 0.01))
    assert sum(probabilidades.values()) == pytest.approx(1)


def test_lo_que_ya_tiene_queda_en_cero_y_el_resto_se_reparte():
    probabilidades = predecir(de_ana({FILO: 6, RELOJ: 2, CUCHILLA: 2}, anteriores=1), tiene=[FILO])
    assert probabilidades == pytest.approx({MANAMUNE: 0, FILO: 0, CUCHILLA: 0.5, RELOJ: 0.5}, abs=1e-6)


def test_las_partidas_del_parche_actual_pesan_mas():
    cuentas = [*de_ana({FILO: 4}), *de_ana({RELOJ: 4}, actual=True)]
    probabilidades = predecir(cuentas, ajustes=replace(SIN_MEZCLA, peso=3))
    assert (probabilidades[FILO], probabilidades[RELOJ]) == pytest.approx((0.25, 0.75))


def test_con_pocas_partidas_se_acerca_a_lo_habitual_en_el_rol():
    """La mezcla de 10 pesa como 10 objetos completados más, repartidos como en todo el rol."""
    cuentas = [
        *de_ana({FILO: 2}),
        *de_ana({FILO: 28, RELOJ: 70}, campeon="Berta"),
        *de_ana({CUCHILLA: 10}, campeon="Berta", anteriores=1),
    ]
    del_rol = (30 + SUELO) / (100 + 4 * SUELO)
    ajustes = Ajustes(peso=1, mezcla=10, minimo=0.01)
    assert predecir(cuentas, ajustes=ajustes)[FILO] == pytest.approx((2 + 10 * del_rol) / 12)
    assert predecir(cuentas, ajustes=ajustes, quien=("Nueva", "TOP"))[FILO] == pytest.approx(del_rol)
    # Ana no ha completado nunca un segundo objeto: solo cuenta lo que hace Berta.
    assert predecir(cuentas, ajustes=ajustes, tiene=[FILO])[CUCHILLA] == pytest.approx((10 + SUELO) / (10 + 3 * SUELO))


def test_ningun_objeto_que_le_falte_tiene_probabilidad_cero():
    ajustes = Ajustes(peso=1, mezcla=10, minimo=0.01, potencia=1.5)
    cuentas = de_ana({FILO: 10_000}, anteriores=1)
    probabilidades = predecir(cuentas, ajustes=ajustes, tiene=[RELOJ], avance={FILO: 3000})
    assert {objeto for objeto, probabilidad in probabilidades.items() if probabilidad == 0} == {RELOJ}


def test_con_otro_catalogo_sobran_los_retirados_y_caben_los_nuevos():
    """Quita la Cuchilla y estrena la Lanza, como haría un parche."""
    lanza = 9001
    ajustes = Ajustes(peso=1, mezcla=10, minimo=0.01)
    cuentas = de_ana({CUCHILLA: 90, FILO: 10})
    probabilidades = predecir(cuentas, ajustes=ajustes, catalogo=catalogo_de(FILO, lanza))
    assert probabilidades.keys() == {FILO, lanza}
    assert probabilidades[FILO] > 0.95
    assert probabilidades[lanza] > 0


def test_elevar_da_confianza_sin_cambiar_el_orden():
    antes = np.array([[0.5, 0.3, 0.2, 0.0]])
    despues = elevar(antes, 2)
    assert despues[0] == pytest.approx(np.array([0.25, 0.09, 0.04, 0]) / 0.38)
    assert elevar(antes, 1)[0] == pytest.approx(antes[0])


def test_cuenta_los_objetos_de_cada_partida_y_distingue_los_del_parche(tmp_path):
    ana = ("Ana", "TOP")
    crear_tablas(
        tmp_path,
        [
            ("16.23", "EUW1_1", *ana, 900_000, FILO),
            ("16.23", "EUW1_2", *ana, 900_000, FILO),
            ("16.24", "EUW1_3", *ana, 900_000, RELOJ),
            ("16.24", "EUW1_3", *ana, 1_500_000, CUCHILLA),  # el segundo de esa partida
        ],
    )
    with duckdb.connect() as bd:
        partidas = abrir(bd, tmp_path)
        cuentas = contar(bd, partidas, "16.24")
        sin_la_ultima = contar(bd, sorted(partidas)[:2], "16.24")
    assert sorted(cuentas) == sorted(
        [*de_ana({FILO: 2}), *de_ana({RELOJ: 1}, actual=True), *de_ana({CUCHILLA: 1}, actual=True, anteriores=1)]
    )
    assert sin_la_ultima == de_ana({FILO: 2})
