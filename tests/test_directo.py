"""El recolector sigue cada serie hasta el final, y no pierde nada aunque lo corten o falle GRID."""

import contextlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import repeat

import httpx
import pytest
from pydantic import SecretStr
from simulacion import (
    CAMPEONES,
    CATALOGO,
    CUCHILLA,
    FICHAS,
    FILO,
    MANAMUNE,
    MANDOBLE,
    RELOJ,
    SIN_ESTADO,
    acabada,
    anulacion,
    compra,
    en_grid,
    en_un_minuto,
    foto,
    guardar_modelo,
    partida,
    procesar_partidas,
    respuesta,
    sin_empezar,
    venta,
)

from item_race import crudos, directo, features, prediccion
from item_race.config import ClaveEnUso, ClaveRechazada, SinModelo
from item_race.grid import DE_PRUEBA, ESTADO, Grid

EMPIEZA = datetime(2027, 1, 15, 17, tzinfo=UTC)
SERIE, OTRA = "2800001", "2800002"
DE_GRID = re.compile(r"280000\d|Equipo|Campeón \d|\bj\d|Filo|Mandoble|Lanza|16\.24|secret")  # nada de esto se enseña

EVENTOS = [
    compra(15_000, FILO, 1),
    compra(25_000, CUCHILLA, 2),
    anulacion(33_000, compra=CUCHILLA, jugador=2),
    compra(35_000, MANAMUNE, 3),
    venta(65_000, MANAMUNE, 3),
    compra(45_000, MANDOBLE, 4),
    compra(72_000, FILO, 4),
    compra(55_000, RELOJ, 5),
]


class Emision:
    """GRID de mentira y el recolector que lo sigue.

    Cada vez que le preguntan por una serie contesta lo siguiente de su guion. Cuando se acaba, corta el recolector.
    """

    def __init__(self, carpeta, modelos, guiones):
        self.carpeta = carpeta
        self.modelos = modelos
        self.guiones = {serie: iter(guion) for serie, guion in zip((SERIE, OTRA), guiones, strict=False)}
        self.programadas = dict.fromkeys(self.guiones, EMPIEZA)
        self.busquedas = []  # lo que contesta a las primeras; después, las programadas
        self.fichas = dict(FICHAS)
        self.anteriores = {}  # las últimas series de cada jugador
        self.segundos = 0.0
        self.preguntas = []  # a qué hora y por qué serie
        self.centrales = []  # a qué hora se ha preguntado a Central Data
        self.avisos = []
        self.features = {}  # las de cada instante que ha predicho
        self.pasos = 0  # los que faltan para cortarlo; nunca, si es 0

    def paso(self):
        """Cada vez que el recolector espera, pregunta o predice."""
        self.pasos -= 1
        if self.pasos == 0:
            raise KeyboardInterrupt

    def dormir(self, segundos):
        self.paso()
        self.segundos += segundos
        if self.segundos > 24 * 3600:
            raise KeyboardInterrupt  # algo que tenía que acabar no acaba

    def ahora(self):
        return EMPIEZA + timedelta(seconds=self.segundos)

    def responder(self, peticion):
        self.paso()
        pedido = json.loads(peticion.content)["variables"]
        if str(peticion.url) == ESTADO:
            self.preguntas.append((self.segundos, pedido["serie"]))
            una = next(self.guiones[pedido["serie"]], KeyboardInterrupt())
        else:
            self.centrales.append(self.segundos)
            una = self.de_central(pedido)
        if isinstance(una, BaseException):
            raise una
        return httpx.Response(200, content=una if isinstance(una, bytes) else json.dumps(una).encode())

    def de_central(self, pedido):
        if "filtro" not in pedido:
            con_rol = {alias: jugador for alias, jugador in pedido.items() if jugador in self.fichas}
            return {"data": {alias: {"roles": [{"name": self.fichas[j]}]} for alias, j in con_rol.items()}}
        if de_quien := pedido["filtro"].get("livePlayerIds"):
            series = dict.fromkeys(self.anteriores.get(de_quien["in"][0], []), EMPIEZA)
        else:
            series = self.busquedas.pop(0) if self.busquedas else self.programadas
        if isinstance(series, Exception):
            return series
        nodos = [{"node": {"id": i, "startTimeScheduled": inicio.isoformat()}} for i, inicio in series.items()]
        return {"data": {"allSeries": {"edges": nodos}}}

    def predecir(self, partida, *resto):
        self.paso()
        filas = features.calcular(partida, CATALOGO)
        self.features[filas[0]["minuto"]] = filas
        return prediccion.predecir(partida, *resto)

    def seguir(self, *, pasos=0):
        """Devuelve si ha llegado al final de todas las series o se ha cortado antes."""
        self.pasos = pasos
        grid = Grid(
            SecretStr("secreta"),
            transporte=httpx.MockTransport(self.responder),
            reloj=lambda: self.segundos,
            dormir=self.dormir,
        )
        with pytest.MonkeyPatch.context() as parche, contextlib.suppress(KeyboardInterrupt):
            parche.setattr(directo, "predecir", self.predecir)
            directo.seguir(
                grid,
                DE_PRUEBA,
                crudas=self.carpeta / "crudas",
                carpeta=self.carpeta / "directo",
                origen=self.modelos,
                avisar=lambda aviso: self.avisos.append(aviso.split("  ", 1)[1]),  # sin la hora
                ahora=self.ahora,
                dormir=self.dormir,
            )
            return True
        return False

    def guardadas(self, serie=SERIE):
        """Por su nombre, las respuestas que hay en el disco."""
        return {f.name: crudos.leer(f) for f in sorted((self.carpeta / "crudas" / serie).glob("*.json.gz"))}

    def publicado(self, serie=SERIE):
        """Lo que vería la página: por qué partida y segundo va, y qué se predice de cada campeón."""
        with closing(sqlite3.connect(self.carpeta / "directo" / "predicciones.sqlite")) as bd:
            partida = bd.execute("SELECT numero, segundos FROM partidas WHERE serie = ?", [serie]).fetchone()
            filas = bd.execute(
                "SELECT lado, rol, puesto, campeon, objeto, probabilidad, oro_restante FROM predicciones WHERE serie = ?",
                [serie],
            )
            return partida, {fila[:3]: fila[3:] for fila in filas}


@pytest.fixture(scope="module")
def modelos(tmp_path_factory):
    """Entrenado con cinco clasificatorias, dos de ellas de la 16.24, en las que todos completan primero el Filo."""
    carpeta = tmp_path_factory.mktemp("modelos")
    suyos = [(300_000, MANDOBLE), (600_000, FILO)]
    eventos = [compra(ms + jugador, objeto, jugador) for jugador in range(1, 11) for ms, objeto in suyos]
    otros = [compra(900_000, objeto, jugador) for jugador, objeto in enumerate((MANAMUNE, CUCHILLA, RELOJ), start=1)]
    parches = ["16.23"] * 3 + ["16.24"] * 2
    origen = procesar_partidas(carpeta, [(parche, partida([*eventos, *otros])) for parche in parches])
    guardar_modelo(carpeta / "modelos", origen)
    return carpeta / "modelos"


@pytest.fixture
def emitir(tmp_path, modelos, monkeypatch):
    monkeypatch.setattr(directo.catalogos, "cargar", lambda parche: CATALOGO)
    monkeypatch.setattr(directo.catalogos, "cargar_campeones", lambda parche: CAMPEONES)
    emisiones = []

    def crear(*guiones):
        emisiones.append(emision := Emision(tmp_path / str(len(emisiones)), modelos, guiones))
        return emision

    yield crear
    assert [aviso for emision in emisiones for aviso in emision.avisos if DE_GRID.search(aviso)] == []


def respuestas(fotos):
    return [respuesta(una) for una in fotos]


FINAL = respuesta(foto(terminada=True), terminada=True)
EN_JUEGO = "Serie 1: en juego la partida 1. Modelo entrenado con 5 clasificatorias, 2 de su parche"


def test_sigue_una_serie_hasta_el_final(emitir):
    primera = respuestas(en_grid(EVENTOS, minutos=1))
    segunda = [respuesta(foto(terminada=True), una) for una in en_grid(minutos=1, numero=2)]
    entre_las_dos = [respuesta(foto(terminada=True), sin_empezar())] * 2
    emision = emitir([SIN_ESTADO, *primera, *entre_las_dos, *segunda, FINAL])
    assert emision.seguir()
    assert emision.avisos == [
        "Series por seguir: 1",
        EN_JUEGO,
        EN_JUEGO.replace("partida 1", "partida 2"),
        "Serie 1: terminada. Respuestas: 17. Turnos con fallos: 0",
    ]
    assert emision.publicado() == (None, {})
    assert list((emision.carpeta / "crudas").iterdir()) == []


def test_publica_lo_que_predice_de_cada_campeon(emitir):
    emision = emitir(respuestas(en_grid([compra(5_000, MANDOBLE, 9)], minutos=1)))
    assert not emision.seguir()
    partida, predicciones = emision.publicado()
    assert partida == (1, 60)
    with closing(sqlite3.connect(emision.carpeta / "directo" / "predicciones.sqlite")) as bd:
        marca = bd.execute("SELECT equipo_a, equipo_b, generada, recibida FROM partidas").fetchone()
    assert marca == ("Equipo Azul", "Equipo Rojo", "2027-01-15T17:00:00+00:00", "2027-01-15T17:01:11+00:00")
    assert len(predicciones) == 10 * 3
    campeon, objeto, probabilidad, oro_restante = predicciones["B", "BOTTOM", 1]
    assert (campeon, objeto, oro_restante) == ("El Campeón 9", "Filo", 3500 - 1300 - 900)
    assert probabilidad > 0.99


def test_si_el_parche_estrena_un_objeto_tambien_lo_puede_predecir(emitir, monkeypatch):
    """El modelo se ha entrenado con otro catálogo, y nadie ha completado nunca el nuevo."""
    nuevo = replace(CATALOGO.completados[RELOJ], id=9001, nombre="Nuevo")
    estrenado = replace(CATALOGO, completados={RELOJ: CATALOGO.completados[RELOJ], nuevo.id: nuevo})
    monkeypatch.setattr(directo.catalogos, "cargar", lambda parche: estrenado)
    emision = emitir(respuestas([foto()]))
    assert not emision.seguir()
    assert {fila[1] for fila in emision.publicado()[1].values()} == {"Nuevo", "Reloj"}


def test_al_acabar_una_partida_deja_de_ensenarla(emitir):
    emision = emitir([respuesta(foto()), respuesta(foto(terminada=True), sin_empezar())])
    assert not emision.seguir()
    assert emision.publicado() == (None, {})


def test_si_grid_se_queda_sin_datos_no_da_la_partida_por_acabada(emitir):
    guion = [*respuestas(en_grid(EVENTOS, minutos=1)), SIN_ESTADO, SIN_ESTADO]
    emision = emitir(guion)
    assert not emision.seguir()
    assert emision.publicado()[0] == (1, 60)
    assert emision.avisos == ["Series por seguir: 1", EN_JUEGO]


def test_una_partida_nueva_empieza_de_cero(emitir):
    """Aunque no se haya visto terminar la anterior."""
    primera = respuestas(en_grid(EVENTOS, minutos=1))
    emision = emitir([*primera, respuesta(foto(terminada=True), foto(90_000, numero=2))])
    assert not emision.seguir()
    assert emision.avisos[1:] == [EN_JUEGO, EN_JUEGO.replace("partida 1", "partida 2")]
    superior = emision.features[1.5][0]
    assert (superior["campeon"], superior["ingresos"], superior["desde_ultimo"]) == ("Campeón 1", 0, 1.5)


def test_guarda_cada_respuesta_con_su_hora_antes_de_procesarla(emitir):
    llegan = [json.dumps(respuesta(foto()), indent=1).encode(), b'{"data": {"seriesState": {"finished": "secreto"}}}']
    emision = emitir(llegan)
    assert not emision.seguir()
    assert emision.guardadas() == {
        "20270115T170010.200000+0000.json.gz": llegan[0],
        "20270115T170020.400000+0000.json.gz": llegan[1],
    }


def test_se_corte_donde_se_corte_sigue_igual(emitir):
    """Las features llevan la cuenta de lo anterior: solo salen iguales si no se ha perdido nada."""
    guion = [*respuestas(en_grid(EVENTOS, minutos=2)), FINAL]
    entera = emitir(guion)
    assert entera.seguir()
    assert len(entera.features) == 13
    cortada = emitir(guion)
    cortes = 0
    while not cortada.seguir(pasos=1 + cortes % 8):  # ocho pasos son dos turnos: cada vez llega a uno más
        cortes += 1
    assert cortes > 13
    assert cortada.features.items() <= entera.features.items()
    assert len(cortada.features) > 5  # faltan las que llegaron y no dio tiempo a predecir
    assert cortada.avisos[-1] == entera.avisos[-1] == "Serie 1: terminada. Respuestas: 14. Turnos con fallos: 0"
    assert en_un_minuto([hora for hora, _ in cortada.preguntas]) <= 6  # aunque reinicie sin parar


def test_si_empieza_tarde_predice_lo_mismo(emitir):
    guion = respuestas(en_grid(EVENTOS, minutos=3))
    a_tiempo, tarde = emitir(guion), emitir(guion[12:])
    assert not a_tiempo.seguir()
    assert not tarde.seguir()
    assert len(tarde.features) == 7
    assert tarde.publicado() == a_tiempo.publicado()


SIN_RELOJ = foto()
del SIN_RELOJ["clock"]


@pytest.mark.parametrize(
    ("fallo", "explicacion"),
    [
        (httpx.ReadTimeout("secreto"), "GRID no responde (ReadTimeout)"),
        (b"secreto", "GRID no responde (HTTP 200 sin datos)"),
        (
            respuesta(SIN_RELOJ),
            "faltan campos en la respuesta o no son como se esperaba: clock.currentSeconds",
        ),
        ({"data": {"seriesState": {"secreto": 1}}}, "faltan campos en la respuesta o no son como se esperaba: data"),
        (respuesta({"id": "secreto"}), "KeyError en snapshots.py, línea "),
    ],
    ids=["de red", "ilegible", "sin un campo", "sin ninguno", "inesperado"],
)
def test_un_fallo_se_explica_una_vez_y_no_corta_el_directo(emitir, fallo, explicacion):
    antes, despues = respuestas(en_grid(EVENTOS, minutos=1)[:2]), respuestas(en_grid(EVENTOS, minutos=1)[4:])
    emision = emitir([*antes, fallo, fallo, *despues, FINAL])
    assert emision.seguir()
    _, _, problema, arreglado, final = emision.avisos
    assert problema.startswith(f"Serie 1: {explicacion}")
    assert arreglado == "Serie 1: vuelve a ir bien"
    assert final.endswith("Turnos con fallos: 2")
    assert len(emision.features) == 5


def test_lo_que_no_se_entendio_no_impide_reiniciar(emitir):
    emision = emitir([respuesta(foto()), respuesta({"id": "secreto"}), *respuestas([foto(20_000), foto(30_000)])])
    assert not emision.seguir(pasos=12)  # al ir a pedir la última
    a_medias = emision.carpeta / "crudas" / SERIE / "20270115T170031.000000+0000.json.gz"
    a_medias.write_bytes(b"\x1f\x8b")
    assert not emision.seguir()
    assert "Serie 1: sigue desde donde estaba, con 4 respuestas guardadas" in emision.avisos
    assert emision.publicado()[0] == (1, 30)


def test_sigue_varias_series_a_la_vez(emitir):
    larga, corta = respuestas(en_grid(EVENTOS, minutos=2)), respuestas(en_grid(minutos=1))
    emision = emitir(larga, [SIN_ESTADO, *corta, FINAL])
    assert not emision.seguir()
    assert emision.publicado()[0] == (1, 120)
    assert emision.publicado(OTRA) == (None, {})
    assert (len(emision.guardadas()), len(emision.guardadas(OTRA))) == (13, 0)
    for serie in (SERIE, OTRA):
        horas = [hora for hora, cual in emision.preguntas if cual == serie]
        assert en_un_minuto(horas) == 6


def sin_ficha(emision, *jugadores):
    for jugador in jugadores:
        del emision.fichas[jugador]


ACABADA = acabada({"j1": ["Top Lane Quest Reward"], "j4": ["Bot Lane Quest Reward"]})


def test_sin_los_roles_no_predice_y_los_busca_una_vez_por_minuto(emitir):
    emision = emitir(respuestas(en_grid(minutos=4)))
    sin_ficha(emision, "j1", "j4")
    assert not emision.seguir()
    assert emision.avisos[1:] == ["Serie 1: no se sabe con qué rol juega cada uno, y sin eso no se puede predecir"]
    assert emision.publicado() == (None, {})
    # En algo más de cuatro minutos, la búsqueda de series y cinco intentos: las fichas y las series de los dos.
    assert len(emision.centrales) == 1 + 5 * 3


def test_el_rol_que_falta_sale_de_la_partida_anterior_de_la_serie(emitir):
    emision = emitir([respuesta(ACABADA, foto(numero=2))])
    sin_ficha(emision, "j1", "j4")
    assert not emision.seguir()
    assert emision.publicado()[1]["A", "TOP", 1][0] == "El Campeón 1"
    assert emision.publicado()[1]["A", "BOTTOM", 1][0] == "El Campeón 4"
    assert len(emision.centrales) == 2


def test_o_de_su_serie_anterior(emitir):
    emision = emitir(respuestas([foto()]), [SIN_ESTADO, respuesta(ACABADA, terminada=True)])
    emision.programadas.pop(OTRA)
    emision.anteriores = {"j1": [SERIE, OTRA], "j4": [SERIE, OTRA]}  # la primera es la que se está jugando
    sin_ficha(emision, "j1", "j4")
    assert not emision.seguir()
    assert emision.publicado()[1]["A", "TOP", 1][0] == "El Campeón 1"
    assert emision.guardadas(OTRA) == {}


def test_avisa_de_los_nombres_que_no_reconoce(emitir):
    raras = [json.loads(json.dumps(foto(ms), ensure_ascii=False).replace("Poción", "Lanza")) for ms in (0, 10_000)]
    emision = emitir(respuestas(raras))
    assert not emision.seguir()
    assert emision.avisos[2:] == ["Serie 1: no están en Data Dragon 1 de sus objetos y campeones"]
    assert emision.publicado()[0] == (1, 10)


def test_una_busqueda_que_falla_o_sale_vacia_no_deja_nada_a_medias(emitir):
    emision = emitir([*respuestas(en_grid(EVENTOS, minutos=12)), FINAL])
    emision.busquedas = [httpx.ConnectError("secreto"), emision.programadas, {}, httpx.ConnectError("secreto")]
    assert emision.seguir()
    fallo = "No se han podido buscar las series: GRID no responde (ConnectError)"
    assert emision.avisos[:3] == [fallo, "Series por seguir: 1", EN_JUEGO]
    assert emision.avisos[3] == fallo
    assert emision.avisos[4:] == ["Serie 1: terminada. Respuestas: 74. Turnos con fallos: 0"]


def test_espera_a_que_empiece_y_encuentra_las_que_se_anaden(emitir):
    emision = emitir([respuesta(foto()), FINAL], [FINAL])
    dentro_de_dos_horas = EMPIEZA + timedelta(hours=2)
    emision.busquedas = [{SERIE: dentro_de_dos_horas}] * 3
    emision.programadas = {SERIE: dentro_de_dos_horas + timedelta(hours=1), OTRA: dentro_de_dos_horas}
    assert emision.seguir()
    # Empieza a preguntar media hora antes. La primera se ha aplazado una hora.
    primeras = {serie: min(hora for hora, cual in emision.preguntas if cual == serie) for serie in (SERIE, OTRA)}
    assert 2.5 * 3600 <= primeras[SERIE] < 2.5 * 3600 + 70
    assert 1.5 * 3600 <= primeras[OTRA] < 1.5 * 3600 + 70
    assert "Series por seguir: 2" in emision.avisos


def test_deja_las_que_no_acaban_en_doce_horas(emitir):
    emision = emitir(repeat(SIN_ESTADO))
    emision.programadas = {SERIE: EMPIEZA - timedelta(hours=11, minutes=50)}
    assert emision.seguir()
    assert 600 < emision.segundos < 1000
    assert emision.avisos[1].startswith("Serie 1: empezó hace más de 12 horas y no se sigue más")


def test_borra_lo_que_quedara_de_otras_series(emitir):
    emision = emitir([respuesta(foto()), respuesta(foto(10_000))])
    vieja = emision.carpeta / "crudas" / "2700000" / "20270114T170000.000000+0000.json.gz"
    crudos.guardar(vieja, b"{}")
    assert not emision.seguir()
    assert not vieja.parent.exists()
    assert len(emision.guardadas()) == 2


def test_no_puede_haber_dos_a_la_vez(emitir):
    """Entre los dos pasarían del límite."""
    emision = emitir([FINAL])
    with directo._en_exclusiva(emision.carpeta / "directo"), pytest.raises(ClaveEnUso, match="en marcha"):
        emision.seguir()
    assert emision.preguntas == emision.centrales == []
    assert emision.seguir()


def test_sin_modelo_no_llega_a_empezar(emitir, tmp_path):
    emision = emitir([FINAL])
    emision.modelos = tmp_path / "vacia"
    with pytest.raises(SinModelo, match="entrenar"):
        emision.seguir()
    assert emision.centrales == []


def test_si_rechaza_la_clave_no_insiste(emitir):
    rechazo = {"errors": [{"extensions": {"errorType": "UNAUTHENTICATED"}}], "data": None}
    emision = emitir([respuesta(foto()), rechazo, FINAL])
    with pytest.raises(ClaveRechazada):
        emision.seguir()


def test_sin_series_acaba_enseguida(emitir):
    emision = emitir()
    assert emision.seguir()
    assert emision.avisos == ["Series por seguir: 0"]
    assert emision.segundos == 0
