"""Datos inventados con el formato de Data Dragon y de Riot, para probar sin red y sin claves."""

import json
import random
from contextlib import closing

from item_race import crudos, descarga
from item_race.catalogo import interpretar
from item_race.estado import ROLES
from item_race.timeline import Descargada

MINUTO = 60_000


def objeto(nombre, precio, *, de=(), a=(), comprable=True, grieta=True, etiquetas=(), viene_de=None):
    """Un objeto con el formato de Data Dragon, que omite los campos vacíos."""
    datos = {
        "name": nombre,
        "gold": {"total": precio, "purchasable": comprable},
        "maps": {"11": grieta, "12": True},
        "tags": list(etiquetas),
    }
    opcionales = {"from": [str(i) for i in de], "into": [str(i) for i in a], "specialRecipe": viene_de}
    return datos | {campo: valor for campo, valor in opcionales.items() if valor}


def fichero(objetos, version="16.24.1"):
    return json.dumps({"version": version, "data": objetos}).encode()


DAGA, ESPADA, PICO, MANDOBLE, TOMO, TELA, VARA = 1042, 1036, 1037, 1038, 1052, 1029, 1058
MARTILLO, BRAZAL, BRAZAL_USADO, BOTAS, GREBAS, POCION, SUPERVISOR = 3133, 2420, 2421, 1001, 3006, 2003, 3340
FILO, CUCHILLA, MANAMUNE, MURAMANA, RELOJ = 3031, 3071, 3004, 3042, 3157

CATALOGO = interpretar(
    fichero(
        {
            str(DAGA): objeto("Daga", 250, a=[GREBAS, CUCHILLA]),
            str(ESPADA): objeto("Espada", 350, a=[MARTILLO, MANAMUNE]),
            str(PICO): objeto("Pico", 875, a=[FILO]),
            str(MANDOBLE): objeto("Mandoble", 1300, a=[FILO]),
            str(TOMO): objeto("Tomo", 400, a=[BRAZAL]),
            str(TELA): objeto("Tela", 300, a=[BRAZAL]),
            str(VARA): objeto("Vara", 1200, a=[RELOJ]),
            str(MARTILLO): objeto("Martillo", 1050, de=[ESPADA, ESPADA], a=[CUCHILLA, MANAMUNE]),
            str(BRAZAL): objeto("Brazal", 1600, de=[TOMO, TELA, TOMO], a=[RELOJ]),
            str(BRAZAL_USADO): objeto("Brazal usado", 1600, de=[TOMO, TELA, TOMO], a=[RELOJ]),
            str(BOTAS): objeto("Botas", 300, a=[GREBAS], etiquetas=["Boots"]),
            str(GREBAS): objeto("Grebas", 1100, de=[BOTAS, DAGA], etiquetas=["Boots"]),
            str(POCION): objeto("Poción", 50),
            str(SUPERVISOR): objeto("Supervisor", 0),
            str(FILO): objeto("Filo", 3500, de=[MANDOBLE, PICO]),
            str(CUCHILLA): objeto("Cuchilla", 3000, de=[MARTILLO, DAGA]),
            str(MANAMUNE): objeto("Manamune", 2900, de=[MARTILLO, ESPADA], a=[MURAMANA]),
            str(MURAMANA): objeto("Muramana", 2900, comprable=False, viene_de=MANAMUNE),
            str(RELOJ): objeto("Reloj", 3250, de=[VARA, BRAZAL]),
        }
    )
)


# Los jugadores del 1 al 5 son el lado A y del 6 al 10, el B, en el orden de ROLES: el rival del 1 es el 6.


def compra(ms, objeto, jugador=1):
    return {"type": "ITEM_PURCHASED", "timestamp": ms, "participantId": jugador, "itemId": objeto}


def venta(ms, objeto, jugador=1):
    return compra(ms, objeto, jugador) | {"type": "ITEM_SOLD"}


def destruido(ms, objeto, jugador=1):
    return compra(ms, objeto, jugador) | {"type": "ITEM_DESTROYED"}


def anulacion(ms, *, compra=0, venta=0, jugador=1):
    """Sin decir qué se anula, como hace Riot a veces, es la última compra."""
    ids = {"beforeId": compra, "afterId": venta, "goldGain": 0}
    return {"type": "ITEM_UNDO", "timestamp": ms, "participantId": jugador} | ids


def partida(eventos=(), minutos=20, finales=None, roles=ROLES):
    """Una partida con su timeline, tal como la guarda la descarga. Acaba 30 s después del último minuto."""
    momentos = [n * MINUTO for n in range(minutos + 1)] + [minutos * MINUTO + 30_000]
    desde = [0] + momentos[:-1]
    marcos = [
        {
            "timestamp": hasta,
            # Riot pone en el marco siguiente lo que ocurre justo en el límite.
            "events": sorted(
                (e for e in eventos if antes <= e["timestamp"] < hasta), key=lambda evento: evento["timestamp"]
            ),
            "participantFrames": {
                str(j): {"currentGold": 100 * j, "totalGold": 500 + n * (300 + 10 * j), "xp": n * (400 + j)}
                for j in range(1, 11)
            },
        }
        for n, (antes, hasta) in enumerate(zip(desde, momentos, strict=True))
    ]
    participantes = [
        {
            "participantId": j,
            "teamId": 100 if j <= 5 else 200,
            "teamPosition": roles[(j - 1) % 5],
            "championName": f"Campeón {j}",
        }
        | {f"item{n}": objeto for n, objeto in enumerate(((finales or {}).get(j, []) + [0] * 6)[:6])}
        for j in range(1, 11)
    ]
    return {"partida": {"info": {"participants": participantes}}, "timeline": {"info": {"frames": marcos}}}


def leida(*eventos, **opciones):
    return Descargada.model_validate(partida(eventos, **opciones))


def descargar(crudas, identificador, datos, *, parche="16.24", inicio=1_796_860_800_000, descarte=None):
    """Deja la partida como la dejaría la descarga, o la descarta."""
    crudos.guardar(descarga.ruta(crudas, parche, identificador), json.dumps(datos).encode())
    with closing(descarga.Manifiesto(crudas / "manifiesto.sqlite")) as manifiesto:
        if descarte:
            manifiesto.descartar(identificador, parche, "ana", descarte)
        else:
            info = descarga._Info(gameVersion=f"{parche}.1.1", gameDuration=1230, gameStartTimestamp=inicio)
            manifiesto.anotar(identificador, parche, "ana", info, "hash")


def eventos_al_azar(semilla, minutos=20):
    """Compras, ventas, anulaciones y avisos de destrucción sin orden ni concierto, para los diez jugadores."""
    azar = random.Random(semilla)
    se_compran = [o for o in CATALOGO.objetos if o != FILO]  # para que a todos les quede alguno por completar
    eventos = []
    for jugador in range(1, 11):
        ms = 0
        comprados = []
        while (ms := ms + azar.randrange(1, 90_000)) < minutos * MINUTO:
            elegido = azar.choice(se_compran)
            match azar.choices(["compra", "venta", "anulación", "destruido"], [6, 1, 3, 1])[0]:
                case "compra":
                    eventos.append(compra(ms, elegido, jugador))
                    comprados.append(elegido)
                case "venta" if comprados:
                    eventos.append(venta(ms, azar.choice(comprados), jugador))
                case "anulación" if comprados:
                    eventos.append(anulacion(ms, compra=azar.choice([0, comprados.pop()]), jugador=jugador))
                case "destruido":
                    eventos.append(destruido(ms, elegido, jugador))
    return eventos
