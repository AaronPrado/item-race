"""Pasa una partida de Riot, con su timeline, al estado común."""

from pydantic import BaseModel, Field

from item_race.catalogo import Catalogo
from item_race.estado import PUESTOS, Compra, Instante, Jugador, Partida, Puesto

AZUL = 100


class _Participante(BaseModel):
    numero: int = Field(alias="participantId")
    equipo: int = Field(alias="teamId")
    rol: str = Field(alias="teamPosition")
    campeon: str = Field(alias="championName")
    item0: int
    item1: int
    item2: int
    item3: int
    item4: int
    item5: int

    @property
    def puesto(self) -> Puesto:
        return "A" if self.equipo == AZUL else "B", self.rol

    @property
    def objetos(self) -> list[int]:
        return [self.item0, self.item1, self.item2, self.item3, self.item4, self.item5]


class _Info(BaseModel):
    participants: list[_Participante]


class _Partida(BaseModel):
    info: _Info


class _Oro(BaseModel):
    actual: int = Field(alias="currentGold")
    total: int = Field(alias="totalGold")
    experiencia: int = Field(alias="xp")


class _Evento(BaseModel):
    ms: int = Field(alias="timestamp")
    tipo: str = Field(alias="type")
    jugador: int = Field(default=0, alias="participantId")
    objeto: int = Field(default=0, alias="itemId")
    antes: int = Field(default=0, alias="beforeId")
    despues: int = Field(default=0, alias="afterId")


class _Marco(BaseModel):
    ms: int = Field(alias="timestamp")
    jugadores: dict[int, _Oro] = Field(alias="participantFrames")
    eventos: list[_Evento] = Field(alias="events")


class _InfoTimeline(BaseModel):
    frames: list[_Marco]


class _Timeline(BaseModel):
    info: _InfoTimeline


class Descargada(BaseModel):
    """Una partida tal como la guarda la descarga."""

    partida: _Partida
    timeline: _Timeline


class RolesIncompletos(Exception):
    """No hay un jugador por rol en cada equipo, así que no se sabe quién es rival de quién."""


class _Inventario:
    """Lo que lleva un jugador, reconstruido a partir de lo que compra, vende y anula.

    No usa los avisos de objeto destruido. En una compra sobran, porque la receta ya dice qué se gasta,
    y fuera de ellas engañan: salen cuando un objeto se transforma o cuando Viego posee a un rival,
    y en los dos casos el jugador lo conserva.
    """

    def __init__(self, catalogo: Catalogo) -> None:
        self._catalogo = catalogo
        self._objetos: list[int] = []
        self._compras: list[tuple[Compra, list[int]]] = []  # sin anular, con los componentes que gastó cada una

    def aplicar(self, evento: _Evento) -> None:
        objeto, antes, despues = map(self._catalogo.original, (evento.objeto, evento.antes, evento.despues))
        match evento.tipo:
            case "ITEM_PURCHASED" if objeto in self._catalogo.objetos:
                self._compras.append((Compra(evento.ms, objeto), self._catalogo.gastar(objeto, self._objetos)))
                self._objetos.append(objeto)
            case "ITEM_SOLD":
                self._quitar(objeto)
            case "ITEM_UNDO" if despues:
                self._objetos.append(despues)
            case "ITEM_UNDO":
                self._anular_compra(antes)

    def _anular_compra(self, objeto: int) -> None:
        """Riot no avisa de que vuelven los componentes. A veces tampoco dice qué se anula: es la última compra."""
        for posicion, (compra, gastados) in reversed(list(enumerate(self._compras))):
            if objeto in (0, compra.objeto):
                self._quitar(compra.objeto)
                self._objetos += gastados
                del self._compras[posicion]
                return

    def _quitar(self, objeto: int) -> None:
        if objeto in self._objetos:
            self._objetos.remove(objeto)

    def ver(self, oro: _Oro) -> Jugador:
        inventario = sorted(filter(self._catalogo.cuenta, self._objetos))
        completados = [compra for compra, _ in self._compras if compra.objeto in self._catalogo.completados]
        return Jugador(oro.actual, oro.total, oro.experiencia, tuple(inventario), tuple(completados))


def interpretar(descargada: Descargada, catalogo: Catalogo) -> Partida:
    """El estado en cada marco del timeline."""
    participantes = {p.puesto: p for p in descargada.partida.info.participants}
    if participantes.keys() != set(PUESTOS):
        raise RolesIncompletos
    inventarios = {p.numero: _Inventario(catalogo) for p in participantes.values()}
    instantes = []
    for marco in descargada.timeline.info.frames:
        for evento in marco.eventos:
            if evento.jugador in inventarios:
                inventarios[evento.jugador].aplicar(evento)
        jugadores = {
            puesto: inventarios[participantes[puesto].numero].ver(marco.jugadores[participantes[puesto].numero])
            for puesto in PUESTOS
        }
        instantes.append(Instante(marco.ms, jugadores))
    return Partida({puesto: participantes[puesto].campeon for puesto in PUESTOS}, tuple(instantes))


def inventarios_correctos(descargada: Descargada, partida: Partida, catalogo: Catalogo) -> int:
    """En cuántos jugadores coincide el inventario final reconstruido con el que da Riot."""
    final = partida.instantes[-1].jugadores
    return sum(
        sorted(filter(catalogo.cuenta, map(catalogo.original, p.objetos))) == list(final[p.puesto].inventario)
        for p in descargada.partida.info.participants
    )
