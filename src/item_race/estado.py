"""Estado de una partida en un formato común: el mismo venga de Riot o de GRID."""

from dataclasses import dataclass, replace

ROLES = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
NOMBRE_DE_ROL = {"TOP": "Top", "JUNGLE": "Jungla", "MIDDLE": "Medio", "BOTTOM": "Tirador", "UTILITY": "Apoyo"}
LADOS = ("A", "B")  # A es el equipo azul y B, el rojo

type Puesto = tuple[str, str]  # lado y rol, por ejemplo ("A", "TOP")

PUESTOS: tuple[Puesto, ...] = tuple((lado, rol) for rol in ROLES for lado in LADOS)


@dataclass(frozen=True)
class Compra:
    ms: int
    objeto: int


@dataclass(frozen=True)
class Jugador:
    """Lo que se sabe de un jugador en un instante, sin nada que ocurra después."""

    oro: int  # sin gastar
    oro_total: int  # ganado desde el principio
    experiencia: int
    inventario: tuple[int, ...]  # completados y componentes; si tiene dos iguales, salen dos veces
    completados: tuple[Compra, ...]  # los que ha terminado, aunque ya los haya vendido


@dataclass(frozen=True)
class Instante:
    """Una foto de los diez jugadores, con lo ocurrido antes de `ms`."""

    ms: int  # desde el principio de la partida
    jugadores: dict[Puesto, Jugador]


@dataclass(frozen=True)
class Partida:
    campeones: dict[Puesto, str]
    instantes: tuple[Instante, ...]

    def hasta(self, ms: int) -> "Partida":
        """La partida tal como se veía en ese momento."""
        return replace(self, instantes=tuple(i for i in self.instantes if i.ms <= ms))
