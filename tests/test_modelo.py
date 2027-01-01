"""El modelo: qué aprende, qué no puede mirar y cómo se guarda."""

import json
from dataclasses import replace

import duckdb
import numpy as np
import pytest
from simulacion import (
    ARBOLES_DE_PRUEBA,
    CATALOGO,
    CUCHILLA,
    FILO,
    MANAMUNE,
    MANDOBLE,
    RELOJ,
    compra,
    eventos_al_azar,
    guardar_modelo,
    partida,
    procesar_partidas,
)

from item_race import casos, frecuencias, modelo, tablas
from item_race.config import SinModelo
from item_race.modelo import Ajustes, entrenar
from item_race.situaciones import Situaciones

OBJETOS = sorted(CATALOGO.completados)
AJUSTES = Ajustes(peso=2, arboles=40)


@pytest.fixture(autouse=True)
def arboles_pequenos(monkeypatch):
    """Con tan pocas partidas, los de verdad no llegarían a dividir nada."""
    monkeypatch.setattr(modelo, "ARBOLES", ARBOLES_DE_PRUEBA)


def con_rival(quien, objeto):
    """Una partida en la que el superior azul juega contra alguien y completa un objeto en el minuto 10."""
    datos = partida([compra(620_000, objeto), *(compra(620_000 + j, FILO, j) for j in range(2, 11))])
    datos["partida"]["info"]["participants"][5]["championName"] = quien
    return datos


@pytest.fixture(scope="module")
def segun_el_rival(tmp_path_factory):
    """Contra el Mago completa el Reloj y contra el Tanque, la Cuchilla."""
    partidas = [con_rival(*(("Mago", RELOJ) if n % 2 else ("Tanque", CUCHILLA))) for n in range(60)]
    return procesar_partidas(tmp_path_factory.mktemp("rivales"), [("16.24", datos) for datos in partidas])


@pytest.fixture(scope="module")
def al_azar(tmp_path_factory):
    suyos = [(300_000, MANDOBLE), (900_000, FILO)]  # al azar no sale ningún Filo
    filos = [compra(ms + jugador, objeto, jugador) for jugador in range(1, 11) for ms, objeto in suyos]
    eventos = [eventos_al_azar(n) if n % 4 else filos for n in range(16)]
    partidas = [("16.23" if n < 8 else "16.24", partida(de_una)) for n, de_una in enumerate(eventos)]
    return procesar_partidas(tmp_path_factory.mktemp("azar"), partidas)


def entrenar_con(origen, **opciones):
    with duckdb.connect() as bd:
        return entrenar(bd, sorted(tablas.abrir(bd, origen)), "16.24", CATALOGO, AJUSTES, **opciones)


def situacion(*, tiene=(), avance=None, rivales=("Mago", *(f"Campeón {j}" for j in range(7, 11))), objetos=OBJETOS):
    """El superior azul en el minuto 5."""
    return Situaciones(
        quienes=[("Campeón 1", "TOP")],
        tiene=np.array([[objeto in tiene for objeto in objetos]]),
        avance=np.array([[(avance or {}).get(objeto, 0) for objeto in objetos]], np.float32),
        propias=np.array([[5, 100, sum((avance or {}).values())]], np.float32),
        rivales=np.array([rivales]),
    )


def predecir(entrenado, objetos=OBJETOS, **opciones):
    probabilidades = entrenado.probabilidades(situacion(objetos=objetos, **opciones))
    return dict(zip(objetos, probabilidades[0].tolist(), strict=True))


def test_reparte_el_cien_por_cien_entre_los_que_no_tiene(al_azar):
    entrenado = entrenar_con(al_azar)
    probabilidades = predecir(entrenado, tiene=[FILO])
    assert probabilidades.pop(FILO) == 0
    assert min(probabilidades.values()) > 0
    assert sum(probabilidades.values()) == pytest.approx(1)


def test_tiene_en_cuenta_contra_quien_juega(segun_el_rival):
    demas = [f"Campeón {j}" for j in range(7, 11)]
    con, sin = entrenar_con(segun_el_rival), entrenar_con(segun_el_rival, con_rivales=False)
    for rival, objeto, otro in (("Mago", RELOJ, CUCHILLA), ("Tanque", CUCHILLA, RELOJ)):
        probabilidades = predecir(con, rivales=[rival, *demas])
        assert probabilidades[objeto] > 2 * probabilidades[otro]
    assert predecir(sin, rivales=["Mago", *demas]) == predecir(sin, rivales=["Tanque", *demas])


def test_puede_predecir_un_objeto_que_nadie_ha_completado(al_azar):
    columna = OBJETOS.index(RELOJ)
    sin_reloj = entrenar_con(al_azar, sin_objetos=[columna])
    assert sin_reloj.frecuencias.vistos.tolist() == [objeto != RELOJ for objeto in OBJETOS]
    sin_empezar, casi = predecir(sin_reloj), predecir(sin_reloj, avance={RELOJ: 2800})
    assert 0 < sin_empezar[RELOJ] < casi[RELOJ]


def test_vale_para_el_catalogo_de_otro_parche(al_azar):
    """Estrena un objeto igual que el Reloj y retira Manamune."""
    nuevo = 9001
    completados = {i: o for i, o in CATALOGO.completados.items() if i != MANAMUNE}
    completados[nuevo] = replace(CATALOGO.completados[RELOJ], id=nuevo, nombre="Nuevo")
    entrenado = entrenar_con(al_azar)
    otro = entrenado.para(replace(CATALOGO, completados=completados))
    objetos = sorted(completados)
    assert otro.objetos.ids.tolist() == objetos
    assert otro.frecuencias.vistos.tolist() == [objeto != nuevo for objeto in objetos]
    probabilidades = predecir(otro, objetos)
    assert sum(probabilidades.values()) == pytest.approx(1)
    assert min(probabilidades.values()) > 0
    de_antes = [entrenado.objetos.ids.tolist().index(FILO), objetos.index(FILO)]
    assert np.array_equal(entrenado.frecuencias.campeon[..., de_antes[0]], otro.frecuencias.campeon[..., de_antes[1]])
    assert np.array_equal(
        entrenado.frecuencias.juntos[..., de_antes[0], de_antes[0]],
        otro.frecuencias.juntos[..., de_antes[1], de_antes[1]],
    )


def test_con_el_mismo_catalogo_no_cambia_nada(al_azar):
    entrenado = entrenar_con(al_azar)
    assert predecir(entrenado.para(CATALOGO)) == predecir(entrenado)


def test_un_campeon_sin_partidas_usa_lo_habitual_en_su_rol(al_azar):
    sabido = entrenar_con(al_azar).frecuencias
    campeon, rol, rivales = sabido.puestos([("Nuevo", "TOP")], np.array([["Nuevo"] * 5]))
    assert sabido.campeon[campeon, rol, 0] == pytest.approx(sabido.rol[rol, 0])
    assert (sabido.rival[rivales] == 0).all()


def test_ninguna_partida_se_ve_a_si_misma_en_las_frecuencias(tmp_path, monkeypatch):
    """Si se viera, el modelo aprendería a fiarse de frecuencias que ya llevan dentro la respuesta."""
    partidas = [partida(eventos_al_azar(n)) for n in range(16)]
    for n, datos in enumerate(partidas):
        datos["partida"]["info"]["participants"][9]["championName"] = f"Marca {n}"  # para saber de cuál es cada fila
        datos["partida"]["info"]["participants"][4]["championName"] = f"Marca {n}"
    origen = procesar_partidas(tmp_path, [("16.24", datos) for datos in partidas])
    usadas, medidas = {}, []
    contar, candidatos = frecuencias.contar, modelo._candidatos

    def al_contar(compras, *resto):
        sabido = contar(compras, *resto)
        usadas[id(sabido)] = (sabido, set(compras.partida.tolist()))
        return sabido

    def al_preparar(situaciones, objetos, sabido, oculto=None):
        medidas.append((situaciones, sabido))
        return candidatos(situaciones, objetos, sabido, oculto)

    monkeypatch.setattr(frecuencias, "contar", al_contar)
    monkeypatch.setattr(modelo, "_candidatos", al_preparar)
    with duckdb.connect() as bd:
        inicios = sorted(tablas.abrir(bd, origen))
        entrenar(bd, inicios, "16.24", CATALOGO, AJUSTES)
        ejemplos = casos.cargar(bd, inicios, CATALOGO, por_compra=modelo.POR_COMPRA)
    vistas = 0
    for situaciones, sabido in medidas:
        suyas = {f"EUW1_{int(rivales[4].split()[1]):03}" for rivales in situaciones.rivales.tolist()}
        assert suyas.isdisjoint(usadas[id(sabido)][1])
        vistas += len(situaciones.quienes)
    assert vistas == len(ejemplos.real)


def test_no_castiga_a_un_objeto_por_no_completarse_antes_de_existir():
    compras = frecuencias.Compras(
        nombres=np.array([""]),
        partida=np.array(["a", "b"]),
        parche=np.array(["16.23", "16.24"]),
        campeon=np.zeros(2, int),
        rol=np.zeros(2, int),
        numero=np.zeros(2, int),
        objeto=np.array([0, 1]),
        previos=np.zeros((2, 3), bool),
        rivales=np.zeros((2, 5), int),
    )
    disponibles = modelo._disponibles(compras, np.array(["16.23", "16.24"]), 3)
    assert disponibles.tolist() == [[True, False, False], [True, True, False]]


def test_para_entrenar_bastan_unas_filas_de_cada_compra(al_azar):
    with duckdb.connect() as bd:
        inicios = tablas.abrir(bd, al_azar)
        todas, pocas = casos.cargar(bd, inicios, CATALOGO), casos.cargar(bd, inicios, CATALOGO, por_compra=2)
    assert np.array_equal(np.bincount(pocas.compra), np.minimum(np.bincount(todas.compra), 2))
    assert len(pocas.tiene) == len(pocas.quienes) == len(pocas.rivales) == len(pocas.real)
    de_todas = {(fila.tobytes(), *quien) for fila, quien in zip(todas.avance, todas.quienes, strict=True)}
    assert {(fila.tobytes(), *quien) for fila, quien in zip(pocas.avance, pocas.quienes, strict=True)} <= de_todas


def test_guardado_y_leido_predice_lo_mismo(al_azar, tmp_path):
    ficha = guardar_modelo(tmp_path, al_azar)
    leido, suya = modelo.cargar(tmp_path, "16.24")
    assert suya == ficha
    assert (ficha.parche, ficha.partidas, ficha.total) == ("16.24", {"16.23": 8, "16.24": 8}, 16)
    assert predecir(leido) == predecir(entrenar_con(al_azar))
    assert {fichero.name for fichero in tmp_path.iterdir()} == {"16.24.joblib", "16.24.json"}


def test_usa_el_de_su_parche_o_el_ultimo(al_azar, tmp_path):
    for parche in ("16.9", "16.24"):
        guardar_modelo(tmp_path, al_azar, parche, arboles=1)
    assert modelo.cargar(tmp_path, "16.9")[1].parche == "16.9"
    assert modelo.cargar(tmp_path, "17.1")[1].parche == "16.24"
    assert modelo.cargar(tmp_path)[1].parche == "16.24"


def test_no_lee_el_de_otra_version_de_scikit_learn(al_azar, tmp_path):
    guardar_modelo(tmp_path, al_azar, arboles=1)
    fichero = tmp_path / "16.24.json"
    fichero.write_text(json.dumps(json.loads(fichero.read_text()) | {"scikit_learn": "0.1"}))
    with pytest.raises(SinModelo, match="entrenar 16.24"):
        modelo.cargar(tmp_path)


def test_sin_ninguno_dice_como_se_crea(tmp_path):
    with pytest.raises(SinModelo, match="entrenar"):
        modelo.cargar(tmp_path)


def test_el_mandoble_apunta_al_filo(al_azar):
    """Solo sirve para eso, aunque las compras sean al azar."""
    entrenado = entrenar_con(al_azar)
    avance = {FILO: CATALOGO.objetos[MANDOBLE].precio}
    assert predecir(entrenado, avance=avance)[FILO] > predecir(entrenado)[FILO]


def test_deshace_el_equilibrio_entre_los_que_se_completan_y_los_que_no(al_azar):
    entrenado = entrenar_con(al_azar)
    assert 0 < entrenado.equilibrio < 0.7
    # Si con los grupos igualados está a la par, de verdad es uno de cada 101.
    uno_de_cien = replace(entrenado, equilibrio=0.01)
    assert uno_de_cien._desequilibrar(np.array([[0.5, 0.5], [0.0, 1.0]])) == pytest.approx([1 / 101, 1])


def test_los_que_aun_no_existian_no_cuentan_como_descartados(al_azar, monkeypatch):
    monkeypatch.setattr(
        modelo, "_disponibles", lambda compras, parches, objetos: np.zeros((len(parches), objetos), bool)
    )
    etiquetas = ()
    objetos = frecuencias.Objetos.de(CATALOGO, etiquetas)
    with duckdb.connect() as bd:
        inicios = sorted(tablas.abrir(bd, al_azar))
        compras = frecuencias.leer(bd, inicios, CATALOGO)
        ejemplos = casos.cargar(bd, inicios, CATALOGO, por_compra=1)
    _, acierta, _ = modelo._ejemplos(ejemplos, compras, objetos, etiquetas, "16.24", 2, modelo.COLUMNAS)
    assert len(acierta) == len(ejemplos.real)
    assert acierta.all()
