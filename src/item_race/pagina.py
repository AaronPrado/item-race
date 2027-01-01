"""La página que enseña, mientras se juega, lo que publica `directo`."""

import threading
from base64 import b64encode
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

import streamlit as st

from item_race import catalogo as catalogos
from item_race import partida_simulada
from item_race.estado import LADOS, NOMBRE_DE_ROL
from item_race.marcador import RUTA, Campeon, EnJuego, leer

CADA = 10  # segundos entre dos actualizaciones, como las de `directo`
SIN_DATOS = timedelta(seconds=30)  # más de esto sin que llegue nada son varios turnos fallidos de `directo`

CONFIGURACION = {
    "server.address": "localhost",  # solo desde este equipo: Riot no permite una demo pública con una clave personal
    "server.headless": True,  # si no, Streamlit actualiza por su cuenta las skills que tenga instaladas
    "server.fileWatcherType": "none",
    "browser.gatherUsageStats": False,
    "client.toolbarMode": "minimal",
}

ESTILO = Path(__file__).with_name("pagina.css")
LOGO = b64encode(Path(__file__).with_name("logo_grid.svg").read_bytes()).decode()

EXPLICACION = """
Los tres objetos que es más probable que cada campeón complete a continuación y el oro que le falta para cada uno.
Ese oro es un cálculo: no dice cuál de los dos rivales completará antes el suyo.
"""
NOTAS = """
- **Probabilidad:** de que sea el siguiente que complete. La da un modelo entrenado con clasificatorias, que tiene en
  cuenta lo que ese campeón suele completar en su rol, lo que ya ha comprado, lo que cuesta cada objeto y los cinco
  campeones rivales. En partidas profesionales no se ha medido cuánto acierta.
- **Oro que falta:** el precio del objeto, menos los componentes que ya tiene y el oro que lleva sin gastar. Con 0 ya
  puede comprarlo.
- **Retraso:** el tiempo que ha pasado desde lo que se ve. GRID da las partidas unos cinco minutos después de que
  ocurran.
"""
SIMULADA = f"""
**Partida simulada, sin datos de GRID.** Salvo los objetos y sus precios, todo es inventado, también las
probabilidades, que no salen del modelo. La franja de GRID está porque es obligatoria con las partidas de verdad.
Entre los minutos {partida_simulada.CORTE.start // 60} y {partida_simulada.CORTE.stop // 60} no llegan datos, para que
se vea el aviso.
"""

# Textos obligatorios. Los de GRID van junto a sus datos y con su logo, que es de GRID y no se puede retocar.
DATOS_DE_GRID = "Official Riot Esports Data powered by GRID"
SIN_RESPALDO = "item-race and any product on it are not endorsed or sponsored by Riot Games or GRID."
RIOT = (
    "item-race isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone "
    "officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties "
    "are trademarks or registered trademarks of Riot Games, Inc."
)
MATERIAL_DE_RIOT = (
    'item-race was created under Riot Games\' "Legal Jibber Jabber" policy using assets owned by Riot Games. '
    "Riot Games does not endorse or sponsor this project."
)


def abrir(*, simulada: bool) -> None:
    """Sirve la página en este equipo hasta que se corta con Ctrl+C."""
    if not simulada:
        _servir(RUTA, simulada)
        return
    catalogo = catalogos.cargar(partida_simulada.PARCHE)  # antes de servir, para que se vea si no se puede descargar
    with TemporaryDirectory(prefix="item-race-", ignore_cleanup_errors=True) as carpeta:
        ruta = Path(carpeta) / RUTA.name
        threading.Thread(target=partida_simulada.emitir, args=(ruta, catalogo), daemon=True).start()
        _servir(ruta, simulada)


def _servir(ruta: Path, simulada: bool) -> None:
    st.App(partial(dibujar, ruta, simulada=simulada)).run(config=CONFIGURACION)


def dibujar(ruta: Path, *, simulada: bool = False, ahora: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
    st.set_page_config(page_title="item-race", layout="wide")
    st.html(ESTILO)
    st.title("Siguiente objeto de cada campeón", anchor=False)
    st.markdown(EXPLICACION)
    if simulada:
        st.info(SIMULADA)
    st.html(
        f'<div class="grid" lang="en"><img src="data:image/svg+xml;base64,{LOGO}" alt="GRID">'
        f"<p><strong>{DATOS_DE_GRID}</strong><br>{SIN_RESPALDO}</p></div>"
    )
    _partidas(ruta, simulada, ahora)
    st.markdown(NOTAS)
    st.html(f'<footer lang="en"><p>{RIOT}</p><p>{MATERIAL_DE_RIOT}</p></footer>')


@st.fragment(run_every=CADA)
def _partidas(ruta: Path, simulada: bool, ahora: Callable[[], datetime]) -> None:
    """Lo único que cambia, y por eso lo único que se vuelve a dibujar."""
    partidas = leer(ruta)
    for partida in partidas:
        _partida(partida, ahora())
    if partidas:
        return
    if simulada:
        st.info("La partida ha terminado. La siguiente empieza en menos de un minuto.")
    else:
        st.info(
            "No hay predicciones de ninguna partida. Aparecerán aquí mientras se juegue alguna y "
            "`uv run item-race directo` esté en marcha en otra terminal. Para ver la página con una inventada: "
            "`uv run item-race pagina --simulada`."
        )


def _partida(partida: EnJuego, ahora: datetime) -> None:
    marca = partida.marca
    st.html(f"""
        <header class="partida">
            <h2><span class="lado-A">{escape(marca.equipo_a)}</span> <span class="lado-B">{escape(marca.equipo_b)}</span></h2>
            <dl>
                <div><dt>Partida</dt><dd>{marca.numero}</dd></div>
                <div><dt>Reloj</dt><dd>{marca.segundos // 60}:{marca.segundos % 60:02}</dd></div>
                <div><dt>Retraso</dt><dd>{_duracion(ahora - marca.generada)}</dd></div>
            </dl>
        </header>
    """)
    if ahora - marca.recibida > SIN_DATOS:
        st.warning(
            f"**Sin datos nuevos desde hace {_duracion(ahora - marca.recibida)}.** `item-race directo` se ha parado o "
            "GRID no contesta. Lo que sigue es lo último que llegó.",
            icon=":material/warning:",
        )
    lineas = "".join(
        f"<section><h3>{nombre}</h3>{''.join(_campeon(lado, partida.campeones.get((lado, rol))) for lado in LADOS)}</section>"
        for rol, nombre in NOMBRE_DE_ROL.items()
    )
    st.html(f'<div class="lineas">{lineas}</div>')


def _campeon(lado: str, campeon: Campeon | None) -> str:
    if campeon is None:
        return "<p>Sin objetos por completar</p>"
    filas = "".join(
        f"<tr><th>{escape(opcion.objeto)}</th><td>{escape(_porcentaje(opcion.probabilidad))}</td>"
        f"<td>{_miles(opcion.oro_restante)}</td></tr>"
        for opcion in campeon.opciones
    )
    return (
        f'<table><thead><tr><th class="lado-{lado}">{escape(campeon.nombre)}</th><th>Probabilidad</th>'
        f"<th>Oro que falta</th></tr></thead><tbody>{filas}</tbody></table>"
    )


def _porcentaje(probabilidad: float) -> str:
    """Nunca 0 ni 100: poco o muy probable no es imposible ni seguro."""
    entero = round(100 * probabilidad)
    return "<1 %" if entero == 0 else ">99 %" if entero == 100 else f"{entero} %"


def _miles(numero: int) -> str:
    return f"{numero:,}".replace(",", ".")


def _duracion(tiempo: timedelta) -> str:
    """Con dos unidades como mucho: «5 min 8 s» o «3 h 20 min»."""
    minutos, segundos = divmod(int(tiempo.total_seconds()), 60)
    horas, minutos = divmod(minutos, 60)
    dias, horas = divmod(horas, 24)
    if dias:
        return f"{dias} d {horas} h"
    if horas:
        return f"{horas} h {minutos} min"
    return f"{minutos} min {segundos} s" if minutos else f"{segundos} s"
