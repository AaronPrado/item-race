"""Sigue en directo las series del día: guarda lo que responde GRID y publica lo que predice de cada partida."""

import fcntl
import shutil
import time
import traceback
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from pydantic import ValidationError

from item_race import catalogo as catalogos
from item_race import crudos, modelo, roles, snapshots
from item_race.catalogo import Catalogo
from item_race.config import RAIZ, ClaveEnUso, ClaveRechazada
from item_race.grid import TURNO, Grid, GridNoResponde
from item_race.marcador import RUTA, Marca, Marcador
from item_race.parches import ParcheDesconocido, numero_de_cliente
from item_race.prediccion import predecir
from item_race.snapshots import PartidaVista, SerieVista

CRUDAS = RAIZ / "data" / "raw" / "grid"
CARPETA = RUTA.parent
RESPUESTA = "%Y%m%dT%H%M%S.%f%z.json.gz"  # el nombre de cada fichero es su hora de llegada

PLAZO = timedelta(hours=12)  # se siguen las series que empiezan en este plazo, y se dejan si duran más
ADELANTO = timedelta(minutes=30)  # por si alguna empieza antes de su hora
BUSCAR_CADA = timedelta(minutes=5)
REINTENTO = timedelta(minutes=1)
YA = datetime.min.replace(tzinfo=UTC)  # una hora que siempre ha pasado
ANTERIORES = 4  # en cuántas series se busca el último rol de un jugador; la primera puede ser la que se sigue


class SinPreparar(Exception):
    """Falta algo para poder predecir una partida."""


@dataclass(frozen=True)
class _Modelo:
    """Lo que hace falta para predecir las partidas de un parche."""

    catalogo: Catalogo
    campeones: dict[str, str]
    modelo: modelo.Modelo
    ficha: modelo.Ficha
    del_parche: int  # con cuántas partidas de este parche se ha entrenado


@dataclass
class _Serie:
    nombre: str  # su identificador es un dato de GRID y no se muestra
    id: str
    inicio: datetime
    carpeta: Path
    vistas: list[PartidaVista] = field(default_factory=list)  # lo que ha llegado de la partida en juego
    roles: dict[str, str] = field(default_factory=dict)  # los de esa partida; vacío hasta que se saben
    reintento: datetime = YA  # hasta entonces no se vuelven a buscar
    sin_nombre: int = 0  # cuántos objetos y campeones no se han reconocido, como mucho a la vez
    problema: str = ""  # el último, mientras no se arregle
    fallos: int = 0


def _imprimir(texto: str) -> None:
    """Sin esperar a llenar el búfer: esto pasa horas en marcha, y la salida puede ir a un fichero."""
    print(texto, flush=True)


def seguir(
    grid: Grid,
    tipo: str,
    *,
    crudas: Path = CRUDAS,
    carpeta: Path = CARPETA,
    origen: Path = modelo.CARPETA,
    avisar: Callable[[str], None] = _imprimir,
    ahora: Callable[[], datetime] = lambda: datetime.now(UTC),
    dormir: Callable[[float], None] = time.sleep,
) -> None:
    """Sigue las series del día hasta que acaban todas. Si se corta, al repetirlo continúa donde estaba."""
    modelo.cargar(origen)  # si no hay ninguno, mejor saberlo ya que cuando empiece la partida
    with _en_exclusiva(carpeta), closing(Marcador(carpeta / RUTA.name)) as marcador:
        _Recolector(grid, tipo, crudas, origen, marcador, avisar, ahora, dormir).seguir()


@contextmanager
def _en_exclusiva(carpeta: Path) -> Generator[None]:
    """El sistema suelta el cerrojo cuando acaba el proceso, aunque sea de golpe."""
    carpeta.mkdir(parents=True, exist_ok=True)
    with (carpeta / "en_marcha").open("w") as cerrojo:
        try:
            fcntl.flock(cerrojo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ClaveEnUso("Ya hay otro «directo» en marcha. Entre los dos pasarían del límite de GRID") from None
        yield


class _Recolector:
    def __init__(
        self,
        grid: Grid,
        tipo: str,
        crudas: Path,
        origen: Path,
        marcador: Marcador,
        avisar: Callable[[str], None],
        ahora: Callable[[], datetime],
        dormir: Callable[[float], None],
    ) -> None:
        self._grid = grid
        self._tipo = tipo
        self._crudas = crudas
        self._origen = origen
        self._marcador = marcador
        self._escribir = avisar
        self._ahora = ahora
        self._dormir = dormir
        self._series: dict[str, _Serie] = {}  # las que faltan por acabar
        self._acabadas: set[str] = set()
        self._vistas = 0  # para numerarlas
        self._modelos: dict[str, _Modelo] = {}
        self._hasta = ahora() + PLAZO

    def seguir(self) -> None:
        while not self._buscar():
            self._dormir(REINTENTO.total_seconds())
        buscada = self._ahora()
        if self._series:
            self._dormir(TURNO)  # si acaba de reiniciarse, las últimas peticiones aún cuentan para el límite
        while self._series:
            if self._ahora() - buscada >= BUSCAR_CADA:
                self._buscar()
                buscada = self._ahora()
            empezadas = [serie for serie in self._series.values() if serie.inicio - ADELANTO <= self._ahora()]
            for serie in empezadas:
                self._atender(serie)  # cada petición espera a que le toque el turno a su serie
            if not empezadas:
                self._dormir(REINTENTO.total_seconds())

    def _buscar(self) -> bool:
        """Pone al día las series que hay que seguir. Devuelve si lo ha conseguido."""
        desde = self._ahora() - PLAZO
        try:
            programadas = self._grid.series(self._tipo, desde, self._hasta)
        except (GridNoResponde, ValidationError) as error:
            self._avisar(f"No se han podido buscar las series: {_explicar(error)}")
            return False
        antes = len(self._series)
        for identificador, inicio in programadas:
            if identificador in self._series:
                self._series[identificador].inicio = inicio  # puede haberse aplazado
            elif identificador not in self._acabadas:
                self._vistas += 1
                carpeta = self._crudas / identificador
                self._series[identificador] = serie = _Serie(f"Serie {self._vistas}", identificador, inicio, carpeta)
                self._recuperar(serie)
        # Una que falta en la búsqueda no se deja por eso: puede ser un fallo de GRID con la partida a medias.
        for serie in [serie for serie in self._series.values() if serie.inicio < desde]:
            self._cerrar(serie, f"empezó hace más de {PLAZO.total_seconds() / 3600:.0f} horas y no se sigue más")
        self._limpiar()
        if len(self._series) != antes or not self._series:
            self._avisar(f"Series por seguir: {len(self._series)}")
        return True

    def _recuperar(self, serie: _Serie) -> None:
        """Vuelve a leer lo que llegó antes de un corte."""
        guardadas = sorted(serie.carpeta.glob("*.json.gz"))
        for fichero in guardadas:
            try:
                self._anotar(serie, SerieVista.model_validate_json(crudos.leer(fichero)))
            except Exception:  # noqa: BLE001 - la que no se entendió al llegar tampoco se entiende ahora
                serie.fallos += 1
        if guardadas:
            self._avisar(f"{serie.nombre}: sigue desde donde estaba, con {len(guardadas)} respuestas guardadas")

    def _limpiar(self) -> None:
        """Sin la aprobación escrita de GRID, sus respuestas solo se conservan mientras se sigue la serie."""
        for carpeta in self._crudas.glob("*/"):
            if carpeta.name not in self._series:
                shutil.rmtree(carpeta)

    def _atender(self, serie: _Serie) -> None:
        """Un turno de una serie. Si falla, no impide seguir en el siguiente ni atender a las demás."""
        try:
            contenido = self._grid.estado(serie.id)
            if contenido is None:
                return  # aún no ha empezado, o GRID se ha quedado un rato sin datos
            llegada = self._ahora()
            crudos.guardar(serie.carpeta / f"{llegada:{RESPUESTA}}", contenido)
            vista = SerieVista.model_validate_json(contenido)
            if vista.terminada:
                self._cerrar(serie, "terminada")
                self._limpiar()
                return
            self._anotar(serie, vista)
            self._publicar(serie, vista, llegada)
        except ClaveRechazada:
            raise
        except Exception as error:  # noqa: BLE001 - nada inesperado en una respuesta puede cortar un directo
            serie.fallos += 1
            problema = _explicar(error)
            if problema != serie.problema:
                self._avisar(f"{serie.nombre}: {problema}")
            serie.problema = problema
        else:
            if serie.problema:
                self._avisar(f"{serie.nombre}: vuelve a ir bien")
            serie.problema = ""

    def _anotar(self, serie: _Serie, vista: SerieVista) -> None:
        """Añade la partida en juego a lo que ya había llegado de ella. Si es otra, empieza de nuevo."""
        partida = vista.en_juego
        if partida and serie.vistas and (partida.id, partida.lados) == (serie.vistas[-1].id, serie.vistas[-1].lados):
            serie.vistas.append(partida)
        else:
            serie.vistas, serie.roles, serie.reintento = [partida] if partida else [], {}, YA

    def _cerrar(self, serie: _Serie, motivo: str) -> None:
        guardadas = sum(1 for _ in serie.carpeta.glob("*.json.gz"))
        self._avisar(f"{serie.nombre}: {motivo}. Respuestas: {guardadas}. Turnos con fallos: {serie.fallos}")
        self._marcador.quitar(serie.id)
        self._acabadas.add(serie.id)
        del self._series[serie.id]

    def _publicar(self, serie: _Serie, vista: SerieVista, llegada: datetime) -> None:
        if not serie.vistas:
            self._marcador.quitar(serie.id)
            return
        if not serie.roles:
            self._preparar(serie, vista)
        partida = serie.vistas[-1]
        preparado = self._modelo(partida.parche)
        sin_nombre = snapshots.desconocidos(partida, preparado.catalogo, preparado.campeones)
        if sin_nombre > serie.sin_nombre:
            self._avisar(f"{serie.nombre}: no están en Data Dragon {sin_nombre} de sus objetos y campeones")
            serie.sin_nombre = sin_nombre
        estado = snapshots.interpretar(serie.vistas, serie.roles, preparado.catalogo, preparado.campeones)
        nombres = {clave: nombre for nombre, clave in preparado.campeones.items()}
        predicciones = [
            replace(prediccion, campeon=nombres.get(prediccion.campeon, prediccion.campeon))
            for prediccion in predecir(estado, preparado.catalogo, preparado.modelo)
        ]
        equipos = {equipo.color: equipo.nombre for equipo in partida.equipos}
        marca = Marca(partida.numero, equipos["blue"], equipos["red"], partida.segundos, vista.generada, llegada)
        self._marcador.publicar(serie.id, marca, predicciones)

    def _preparar(self, serie: _Serie, vista: SerieVista) -> None:
        """Al empezar cada partida. Cuesta varias peticiones, así que si falla no se repite en todos los turnos."""
        if self._ahora() < serie.reintento:
            raise SinPreparar(serie.problema)
        serie.reintento = self._ahora() + REINTENTO
        partida = serie.vistas[-1]
        preparado = self._modelo(partida.parche)
        serie.roles = self._averiguar_roles(serie, vista)
        self._avisar(
            f"{serie.nombre}: en juego la partida {partida.numero}. Modelo entrenado con "
            f"{preparado.ficha.total} clasificatorias, {preparado.del_parche} de su parche"
        )

    def _modelo(self, parche: str) -> _Modelo:
        parche = numero_de_cliente(parche)
        if parche not in self._modelos:
            catalogo = catalogos.cargar(parche)
            campeones = catalogos.cargar_campeones(parche)
            entrenado, ficha = modelo.cargar(self._origen, parche)
            del_parche = ficha.partidas.get(parche, 0)
            self._modelos[parche] = _Modelo(catalogo, campeones, entrenado.para(catalogo), ficha, del_parche)
        return self._modelos[parche]

    def _averiguar_roles(self, serie: _Serie, vista: SerieVista) -> dict[str, str]:
        equipos = [[jugador.id for jugador in equipo.jugadores] for equipo in serie.vistas[-1].equipos]
        fichas = self._grid.fichas([jugador for equipo in equipos for jugador in equipo])
        repartidos: dict[str, str] = {}
        for equipo in equipos:
            reparto = roles.averiguar(equipo, fichas, lambda jugador: self._ultimo_rol(jugador, serie, vista))
            if not reparto:
                raise SinPreparar("no se sabe con qué rol juega cada uno, y sin eso no se puede predecir")
            repartidos |= reparto
        return repartidos

    def _ultimo_rol(self, jugador: str, serie: _Serie, vista: SerieVista) -> str | None:
        """El de su última partida terminada: de esta serie o, si no ha jugado ninguna, de las anteriores."""
        for partida in vista.acabadas:
            if rol := roles.al_acabar(partida).get(jugador):
                return rol
        for anterior in self._grid.anteriores(jugador, self._ahora(), ANTERIORES):
            contenido = self._grid.estado(anterior.serie) if anterior.serie != serie.id else None
            for partida in SerieVista.model_validate_json(contenido).acabadas if contenido else []:
                if rol := roles.al_acabar(partida).get(jugador):
                    return rol
        return None

    def _avisar(self, texto: str) -> None:
        self._escribir(f"{self._ahora().astimezone():%H:%M}  {texto}")


def _explicar(error: Exception) -> str:
    """Qué ha fallado, sin ningún valor de GRID. Los mensajes de otras excepciones podrían llevarlos."""
    if isinstance(error, SinPreparar):
        return str(error)
    if isinstance(error, GridNoResponde):
        return f"GRID no responde ({error})"
    if isinstance(error, ParcheDesconocido | httpx.HTTPError):
        return f"no se ha podido leer de Data Dragon el parche de la partida ({type(error).__name__})"
    if isinstance(error, ValidationError):
        campos = {".".join(str(paso) for paso in fallo["loc"] if isinstance(paso, str)) for fallo in error.errors()}
        return f"faltan campos en la respuesta o no son como se esperaba: {', '.join(sorted(campos))}"
    pasos = traceback.extract_tb(error.__traceback__)
    propio = next((paso for paso in reversed(pasos) if Path(__file__).parent in Path(paso.filename).parents), pasos[-1])
    return f"{type(error).__name__} en {Path(propio.filename).name}, línea {propio.lineno}"
