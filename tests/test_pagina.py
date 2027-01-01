"""Lo que enseña la página, a partir de lo que publica el recolector."""

import re
import signal
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from xml.etree import ElementTree

import httpx
import pytest
from simulacion import CATALOGO, CUCHILLA, FILO, RELOJ
from streamlit.runtime.scriptrunner_utils.script_run_context import ScriptRunContext
from streamlit.testing.v1 import AppTest

from item_race import pagina, partida_simulada
from item_race.catalogo import Objeto
from item_race.estado import PUESTOS
from item_race.marcador import Marca, Marcador, leer
from item_race.prediccion import Candidato, Prediccion

AHORA = datetime(2027, 1, 15, 17, 5, 8, tzinfo=UTC)
DE_GRID = (
    "Official Riot Esports Data powered by GRID",
    "item-race and any product on it are not endorsed or sponsored by Riot Games or GRID.",
)
DE_RIOT = (
    "item-race isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone "
    "officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties "
    "are trademarks or registered trademarks of Riot Games, Inc."
)
MATERIAL_DE_RIOT = (
    'item-race was created under Riot Games\' "Legal Jibber Jabber" policy using assets owned by Riot Games. '
    "Riot Games does not endorse or sponsor this project."
)
ORDEN = """
import signal, sys
from pathlib import Path
from item_race import cli, pagina

signal.signal(signal.SIGINT, signal.default_int_handler)  # quien lanza los tests puede haberla desactivado
pagina.RUTA = Path(sys.argv[1])
sys.exit(cli.main(["pagina"]))
"""


@pytest.fixture(autouse=True)
def _mismo_main(monkeypatch):
    """`AppTest` cambia `__main__` y no lo devuelve, y sin el suyo fallan los procesos que lanza `procesar`."""
    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])


@pytest.fixture
def ruta(tmp_path):
    return tmp_path / "predicciones.sqlite"


@pytest.fixture
def marcador(ruta):
    with closing(Marcador(ruta)) as abierto:
        yield abierto


def marca(numero=1, equipos=("Equipo Azul", "Equipo Rojo"), segundos=1207, desde=timedelta(seconds=4)):
    return Marca(numero, *equipos, segundos, AHORA - timedelta(minutes=5, seconds=8), AHORA - desde)


def predicciones(candidatos=((FILO, 0.623, 1240), (CUCHILLA, 0.2, 0), (RELOJ, 0.004, 900)), **otros):
    """Las mismas para todos, menos las que se pidan de un rol: `top=[...]`."""
    return [
        Prediccion(
            lado,
            rol,
            f"{rol.capitalize()} {lado}",
            tuple(Candidato(CATALOGO.completados[c[0]], *c[1:]) for c in otros.get(rol.lower(), candidatos)),
        )
        for lado, rol in PUESTOS
    ]


def abrir(ruta, simulada=False):
    def guion(ruta, simulada, ahora):
        from item_race.pagina import dibujar

        dibujar(ruta, simulada=simulada, ahora=lambda: ahora)

    abierta = AppTest.from_function(guion, args=(ruta, simulada, AHORA)).run()
    assert not abierta.exception
    return abierta


def cabeceras(abierta):
    """De cada partida, los equipos y los datos que van con su nombre."""
    arboles = [ElementTree.fromstring(bloque.value) for bloque in abierta.html if 'class="partida"' in bloque.value]
    return [
        (
            [equipo.text for equipo in arbol.iter("span")],
            {par.findtext("dt"): par.findtext("dd") for par in arbol.iter("div")},
        )
        for arbol in arboles
    ]


def lineas(abierta):
    """De cada partida, sus líneas: el rol y lo que se lee en cada lado, por filas."""
    arboles = [ElementTree.fromstring(bloque.value) for bloque in abierta.html if 'class="lineas"' in bloque.value]
    return [
        [
            (rol.text, *([[celda.text for celda in fila] for fila in lado.iter("tr")] or lado.text for lado in lados))
            for rol, *lados in arbol
        ]
        for arbol in arboles
    ]


def test_cinco_pares_de_rivales_con_tres_objetos_cada_uno(marcador, ruta):
    marcador.publicar("7", marca(), predicciones())
    abierta = abrir(ruta)
    assert cabeceras(abierta) == [
        (["Equipo Azul", "Equipo Rojo"], {"Partida": "1", "Reloj": "20:07", "Retraso": "5 min 8 s"})
    ]
    [partida] = lineas(abierta)
    assert [rol for rol, *_ in partida] == ["Top", "Jungla", "Medio", "Tirador", "Apoyo"]
    objetos = [["Filo", "62 %", "1.240"], ["Cuchilla", "20 %", "0"], ["Reloj", "<1 %", "900"]]
    for (_, azul, rojo), rol in zip(partida, ("Top", "Jungle", "Middle", "Bottom", "Utility"), strict=True):
        assert azul == [[f"{rol} A", "Probabilidad", "Oro que falta"], *objetos]
        assert rojo == [[f"{rol} B", "Probabilidad", "Oro que falta"], *objetos]


def test_dice_que_el_oro_no_predice_quien_acaba_antes(ruta):
    assert "no dice cuál de los dos rivales completará antes el suyo" in abrir(ruta).markdown[0].value.replace(
        "\n", " "
    )


@pytest.mark.parametrize(
    ("desde", "avisa"),
    [
        (timedelta(seconds=30), None),
        (timedelta(seconds=31), "31 s"),
        (timedelta(minutes=12, seconds=3), "12 min 3 s"),
        (timedelta(hours=3, minutes=20, seconds=3), "3 h 20 min"),
        (timedelta(days=2, hours=4), "2 d 4 h"),
    ],
)
def test_avisa_si_no_llega_nada_nuevo(desde, avisa, marcador, ruta):
    marcador.publicar("7", marca(desde=desde), predicciones())
    marcador.publicar("8", marca(), predicciones())
    avisos = " ".join(aviso.value for aviso in abrir(ruta).warning)
    assert re.findall(r"Sin datos nuevos desde hace (.*?)\.", avisos) == ([avisa] if avisa else [])


def test_varias_partidas_a_la_vez(marcador, ruta):
    marcador.publicar("8", marca(numero=3, equipos=("C", "D")), predicciones())
    marcador.publicar("7", marca(numero=2, equipos=("A", "B")), predicciones())
    abierta = abrir(ruta)
    assert [(equipos, datos["Partida"]) for equipos, datos in cabeceras(abierta)] == [
        (["A", "B"], "2"),
        (["C", "D"], "3"),
    ]
    assert len(lineas(abierta)) == 2


def test_sin_partidas_dice_como_empezar(ruta):
    [aviso] = abrir(ruta).info
    assert "uv run item-race directo" in aviso.value
    assert "uv run item-race pagina --simulada" in aviso.value


def test_a_quien_le_faltan_objetos_no_descoloca_a_los_demas(marcador, ruta):
    marcador.publicar("7", marca(), predicciones(top=[], jungle=[(FILO, 0.999, 10)]))
    [[top, jungla, medio, *_]] = lineas(abrir(ruta))
    assert top == ("Top", "Sin objetos por completar", "Sin objetos por completar")
    assert jungla[1][1:] == [["Filo", ">99 %", "10"]]
    assert len(medio[1]) == 4


def test_los_nombres_no_se_interpretan_como_html(marcador, ruta):
    equipos = ("<b>Negrita</b>", 'Uno & "Otro"')
    candidatos = (Candidato(Objeto(1, "Jak'Sho & <i>cía</i>", 3000, ()), 0.5, 10),)
    marcador.publicar("7", marca(equipos=equipos), [Prediccion("A", "TOP", "Nunu & <i>Willump</i>", candidatos)])
    abierta = abrir(ruta)
    assert cabeceras(abierta)[0][0] == list(equipos)
    [[(_, [[campeon, *_], [objeto, *_]], _), *_]] = lineas(abierta)
    assert (campeon, objeto) == ("Nunu & <i>Willump</i>", "Jak'Sho & <i>cía</i>")


@pytest.mark.parametrize("simulada", [False, True])
@pytest.mark.parametrize("en_juego", [False, True])
def test_siempre_estan_los_avisos_obligatorios(simulada, en_juego, marcador, ruta):
    if en_juego:
        marcador.publicar("7", marca(), predicciones())
    abierta = abrir(ruta, simulada)
    bloques = [bloque.value for bloque in abierta.html]
    junto_al_logo = next(bloque for bloque in bloques if f"base64,{pagina.LOGO}" in bloque)
    assert all(aviso in junto_al_logo for aviso in DE_GRID)
    assert all(any(aviso in bloque for bloque in bloques) for aviso in (DE_RIOT, MATERIAL_DE_RIOT))
    assert any("Partida simulada" in aviso.value for aviso in abierta.info) == simulada


def test_se_actualiza_sola_cada_diez_segundos(marcador, ruta, monkeypatch):
    mensajes, enviar = [], ScriptRunContext.enqueue

    def anotar(contexto, mensaje):
        mensajes.append(mensaje)
        enviar(contexto, mensaje)

    monkeypatch.setattr(ScriptRunContext, "enqueue", anotar)
    marcador.publicar("7", marca(), predicciones())
    abrir(ruta)
    [pedida] = [mensaje.auto_rerun for mensaje in mensajes if mensaje.WhichOneof("type") == "auto_rerun"]
    assert pedida.interval == 10
    de_las_partidas = [m.delta for m in mensajes if 'class="lineas"' in m.delta.new_element.html.body]
    assert {delta.fragment_id for delta in de_las_partidas} == {pedida.fragment_id}


def test_la_simulada_no_toca_los_datos_de_verdad(monkeypatch):
    servida = SimpleNamespace()

    def servir(ruta, simulada):
        servida.ruta, servida.simulada, servida.partidas = ruta, simulada, leer(ruta)

    def emitir(ruta, catalogo):
        assert catalogo == CATALOGO
        with closing(Marcador(ruta)) as marcador:
            marcador.publicar("simulada", marca(), predicciones())

    monkeypatch.setattr(pagina.catalogos, "cargar", {partida_simulada.PARCHE: CATALOGO}.get)
    monkeypatch.setattr(partida_simulada, "emitir", emitir)
    monkeypatch.setattr(pagina.threading.Thread, "start", pagina.threading.Thread.run)
    monkeypatch.setattr(pagina, "_servir", servir)
    pagina.abrir(simulada=True)
    assert servida.simulada
    assert len(servida.partidas) == 1
    assert not servida.ruta.is_relative_to(pagina.RUTA.parent)
    assert not servida.ruta.exists()


def test_la_orden_la_sirve_solo_en_este_equipo_hasta_que_se_corta(ruta):
    orden = [sys.executable, "-c", ORDEN, str(ruta)]
    with subprocess.Popen(orden, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proceso:
        try:
            assert proceso.stdout and proceso.stderr
            url = next(hallada[0] for linea in proceso.stdout if (hallada := re.search(r"http://localhost:\d+", linea)))
            with httpx.Client(transport=httpx.HTTPTransport(retries=5)) as cliente:
                assert cliente.get(f"{url}/_stcore/health").text == "ok"
            with pytest.raises(httpx.ConnectError):  # la aceptaría si escuchara en todas las direcciones
                httpx.get(url.replace("localhost", "127.0.0.2"))
            proceso.send_signal(signal.SIGINT)
            assert proceso.wait(timeout=10) == 130
            assert proceso.stderr.read() == "Cortado\n"
        finally:
            proceso.kill()  # si algo ha fallado, para no quedarse esperando
