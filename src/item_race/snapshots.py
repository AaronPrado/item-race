"""Pasa las respuestas de GRID, que son fotos de la serie en un momento, al estado común."""

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, Self

from pydantic import AliasPath, BaseModel, ConfigDict, Field, model_validator

from item_race.catalogo import Catalogo
from item_race.estado import LADOS, PUESTOS, ROLES, Compra, Instante, Jugador, Partida, Puesto

COLORES = dict(zip(("blue", "red"), LADOS, strict=True))


class DeGrid(BaseModel):
    """Lo que llega de GRID. Los errores no enseñan sus valores, porque los términos limitan quién puede verlos."""

    model_config = ConfigDict(hide_input_in_errors=True)


class _Pila(DeGrid):
    """Un objeto del inventario. Si el jugador lleva dos iguales, salen una vez con cantidad 2."""

    nombre: str = Field(alias="name")
    cantidad: int = Field(alias="quantity")


class JugadorVisto(DeGrid):
    id: str
    participa: str = Field(alias="participationStatus")
    campeon: str = Field(validation_alias=AliasPath("character", "name"))
    oro: int = Field(alias="money")
    oro_total: int = Field(alias="totalMoneyEarned")
    experiencia: int = Field(alias="experiencePoints")
    inventario: list[_Pila] = Field(validation_alias=AliasPath("inventory", "items"))


class Equipo(DeGrid):
    nombre: str = Field(alias="name")
    color: str = Field(alias="side")
    apuntados: list[JugadorVisto] = Field(alias="players")

    @property
    def jugadores(self) -> list[JugadorVisto]:
        """Sin los suplentes."""
        return [jugador for jugador in self.apuntados if jugador.participa == "active"]


class PartidaVista(DeGrid):
    """Una partida empezada, tal como estaba en una respuesta."""

    id: str
    numero: int = Field(alias="sequenceNumber")  # dentro de la serie, desde 1
    segundos: int = Field(validation_alias=AliasPath("clock", "currentSeconds"))
    parche: str = Field(validation_alias=AliasPath("titleVersion", "name"))
    equipos: list[Equipo] = Field(alias="teams")

    @model_validator(mode="after")
    def _cinco_contra_cinco(self) -> Self:
        colores = {equipo.color for equipo in self.equipos if len(equipo.jugadores) == len(ROLES)}
        if len(self.equipos) != len(COLORES) or colores != COLORES.keys():
            raise ValueError("no son dos equipos de cinco, uno azul y otro rojo")
        return self

    @property
    def lados(self) -> dict[str, str]:
        """El de cada jugador."""
        return {jugador.id: COLORES[equipo.color] for equipo in self.equipos for jugador in equipo.jugadores}


class SerieVista(DeGrid):
    """Una serie, tal como estaba en una respuesta. Recibe el JSON entero."""

    terminada: bool = Field(validation_alias=AliasPath("data", "seriesState", "finished"))
    generada: datetime = Field(validation_alias=AliasPath("data", "seriesState", "updatedAt"))
    # Sin interpretar, porque a las que no han empezado les faltan campos: GRID omite los que no tienen valor.
    partidas: list[dict[str, Any]] = Field(validation_alias=AliasPath("data", "seriesState", "games"))

    @property
    def en_juego(self) -> PartidaVista | None:
        abiertas = [partida for partida in self.partidas if partida["started"] and not partida["finished"]]
        return PartidaVista.model_validate(abiertas[-1]) if abiertas else None

    @property
    def acabadas(self) -> list[PartidaVista]:
        """De la más reciente a la más antigua."""
        return [PartidaVista.model_validate(p) for p in reversed(self.partidas) if p["started"] and p["finished"]]


class _Completados:
    """Los objetos que completa un jugador. GRID no avisa de las compras: se deducen de lo que lleva cada vez."""

    def __init__(self) -> None:
        self._compras: list[Compra] = []
        self._recientes: list[Compra] = []  # las que se vieron por primera vez en la respuesta anterior
        self._antes: Counter[int] = Counter()

    def ver(self, ms: int, completados: Iterable[int]) -> tuple[Compra, ...]:
        ahora = Counter(completados)
        perdidos = self._antes - ahora
        for compra in self._recientes:
            # Si no dura dos respuestas seguidas, no cuenta: anuló la compra, o es Viego y era de un rival.
            if perdidos[compra.objeto]:
                perdidos[compra.objeto] -= 1
                self._compras.remove(compra)
        self._recientes = [Compra(ms, objeto) for objeto in (ahora - self._antes).elements()]
        self._compras += self._recientes
        self._antes = ahora
        return tuple(self._compras)


def interpretar(
    vistas: Iterable[PartidaVista], roles: Mapping[str, str], catalogo: Catalogo, campeones: Mapping[str, str]
) -> Partida:
    """El estado en cada respuesta de una misma partida, que llegan por orden. `roles` da el de cada jugador."""
    fotos = _en_orden(vistas)
    puestos: dict[str, Puesto] = {jugador: (lado, roles[jugador]) for jugador, lado in fotos[0].lados.items()}
    objetos = {  # solo los que cuentan, porque los demás pueden repetir nombre
        objeto.nombre: original
        for objeto in catalogo.objetos.values()
        if catalogo.cuenta(original := catalogo.original(objeto.id))
    }
    completados = {jugador: _Completados() for jugador in puestos}

    def ver(jugador: JugadorVisto, ms: int) -> Jugador:
        llevados = [objetos[p.nombre] for p in jugador.inventario if p.nombre in objetos for _ in range(p.cantidad)]
        inventario = tuple(sorted(llevados))
        compras = completados[jugador.id].ver(ms, (objeto for objeto in inventario if objeto in catalogo.completados))
        return Jugador(jugador.oro, jugador.oro_total, jugador.experiencia, inventario, compras)

    instantes = []
    for foto in fotos:
        ms = foto.segundos * 1000
        jugadores = {puestos[jugador.id]: ver(jugador, ms) for equipo in foto.equipos for jugador in equipo.jugadores}
        instantes.append(Instante(ms, {puesto: jugadores[puesto] for puesto in PUESTOS}))
    elegidos = {
        puestos[jugador.id]: campeones.get(jugador.campeon, jugador.campeon)
        for equipo in fotos[0].equipos
        for jugador in equipo.jugadores
    }
    return Partida({puesto: elegidos[puesto] for puesto in PUESTOS}, tuple(instantes))


def desconocidos(vista: PartidaVista, catalogo: Catalogo, campeones: Mapping[str, str]) -> int:
    """Cuántos objetos y campeones no están en Data Dragon con ese nombre, así que no se tienen en cuenta."""
    jugadores = [jugador for equipo in vista.equipos for jugador in equipo.jugadores]
    objetos = {pila.nombre for jugador in jugadores for pila in jugador.inventario}
    return len(objetos - catalogo.nombres) + len({jugador.campeon for jugador in jugadores} - campeones.keys())


def _en_orden(vistas: Iterable[PartidaVista]) -> list[PartidaVista]:
    """Una por instante. Si el reloj se para o retrocede, como al rehacer una jugada, vale lo último que llegó."""
    utiles: list[PartidaVista] = []
    for vista in vistas:
        while utiles and utiles[-1].segundos >= vista.segundos:
            utiles.pop()
        utiles.append(vista)
    return utiles
