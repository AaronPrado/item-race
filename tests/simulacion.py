"""Datos inventados con el formato de Data Dragon, de Riot y de GRID, para probar sin red y sin claves."""

import json
import random
from collections import Counter
from contextlib import closing

import duckdb
import pytest

from item_race import crudos, descarga, modelo, tablas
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
MISION = 1221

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
            str(MISION): objeto("Top Lane Quest Reward", 0, comprable=False, grieta=False),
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


def eventos_espaciados(semilla, minutos=20):
    """También al azar, pero nada dura menos de 20 segundos salvo lo que se anula, que no llega a 10.

    Así, todo lo que cuenta en Riot se ve dos veces seguidas si se mira cada 10 segundos.
    """
    azar = random.Random(semilla)
    se_compran = [o for o in CATALOGO.objetos if o != FILO]
    eventos = []
    for jugador in range(1, 11):
        ms = 0
        comprados = []
        while (ms := ms + azar.randrange(20_000, 80_000)) < minutos * MINUTO:
            elegido = azar.choice(se_compran)
            match azar.choices(["compra", "venta", "anulación", "destruido"], [6, 1, 2, 1])[0]:
                case "compra":
                    eventos.append(compra(ms, elegido, jugador))
                    comprados.append(elegido)
                case "venta" if comprados:
                    eventos.append(venta(ms, azar.choice(comprados), jugador))
                case "anulación":
                    anulada = anulacion(
                        ms + azar.randrange(1, 10_000), compra=azar.choice([0, elegido]), jugador=jugador
                    )
                    eventos += [compra(ms, elegido, jugador), anulada]
                case "destruido":
                    eventos.append(destruido(ms, elegido, jugador))
    return eventos


# En GRID, el jugador 1 es «j1» y lleva a «El Campeón 1», que en Riot es «Campeón 1».

CAMPEONES = {f"El Campeón {j}": f"Campeón {j}" for j in range(1, 11)}
ROL_DE = {f"j{j}": ROLES[(j - 1) % 5] for j in range(1, 11)}
FICHAS = {f"j{j}": ("top", "jungle", "mid", "bot", "support")[(j - 1) % 5] for j in range(1, 11)}
SE_VEN_COMO = {MANAMUNE: MURAMANA, BRAZAL: BRAZAL_USADO}  # a los jugadores pares ya se les han transformado
OTROS_OBJETOS = [{"name": "Poción", "quantity": 2}, {"name": "Top Lane Quest Reward", "quantity": 1}]
SIN_ESTADO = {"data": {}}  # antes de empezar una serie y, a veces, un rato a mitad; GRID omite los campos sin valor


def en_grid(eventos=(), minutos=20, *, cada=10_000, **opciones):
    """La misma partida en el formato de GRID: no dice qué ha pasado, sino cómo está todo cada 10 segundos."""
    pendientes = sorted(eventos, key=lambda evento: evento["timestamp"])
    llevan = {j: [] for j in range(1, 11)}
    antes_de_comprar = {}
    fotos = []
    for ms in range(0, minutos * MINUTO + 1, cada):
        while pendientes and pendientes[0]["timestamp"] < ms:
            evento = pendientes.pop(0)
            suyo, objeto = llevan[evento["participantId"]], CATALOGO.original(evento.get("itemId", 0))
            match evento["type"]:
                case "ITEM_PURCHASED":
                    antes_de_comprar[evento["participantId"]] = list(suyo)
                    CATALOGO.gastar(objeto, suyo)
                    suyo.append(objeto)
                case "ITEM_SOLD" if objeto in suyo:
                    suyo.remove(objeto)
                case "ITEM_UNDO":
                    suyo[:] = antes_de_comprar[evento["participantId"]]
        fotos.append(foto(ms, llevan, **opciones))
    return fotos


def foto(ms=0, llevan=None, *, numero=1, parche="16.24", terminada=False):
    """Una partida de GRID en un momento. `llevan` son los objetos de cada jugador."""

    def jugador(j):
        objetos = (llevan or {}).get(j, [])
        nombres = Counter(CATALOGO.objetos[SE_VEN_COMO.get(o, o) if j % 2 == 0 else o].nombre for o in objetos)
        return {
            "id": f"j{j}",
            "participationStatus": "active",
            "character": {"name": f"El Campeón {j}"},
            "money": 100 * j,
            "totalMoneyEarned": 500 + ms * (300 + 10 * j) // MINUTO,
            "experiencePoints": ms * (400 + j) // MINUTO,
            "inventory": {"items": [{"name": n, "quantity": veces} for n, veces in nombres.items()] + OTROS_OBJETOS},
        }

    return {
        "id": f"partida{numero}",
        "sequenceNumber": numero,
        "started": True,
        "finished": terminada,
        "clock": {"currentSeconds": ms // 1000},
        "titleVersion": {"name": parche},
        # Ni los equipos ni los jugadores vienen en un orden que diga algo.
        "teams": [
            {"name": "Equipo Rojo", "side": "red", "players": [jugador(j) for j in range(10, 5, -1)]},
            {"name": "Equipo Azul", "side": "blue", "players": [jugador(j) for j in (3, 1, 5, 2, 4)]},
        ],
    }


def sin_empezar(numero=2):
    """Le faltan los campos que aún no tienen valor."""
    vacia = foto(numero=numero)
    del vacia["titleVersion"]
    for equipo in vacia["teams"]:
        for jugador in equipo["players"]:
            del jugador["character"]
    return vacia | {"started": False}


def acabada(objetos):
    """Una partida terminada en la que cada jugador acaba con los objetos que se digan, por su nombre."""
    datos = foto(terminada=True)
    for equipo in datos["teams"]:
        for jugador in equipo["players"]:
            nombres = objetos.get(jugador["id"], ["Filo"])
            jugador["inventory"]["items"] = [{"name": nombre, "quantity": 1} for nombre in nombres]
    return datos


def respuesta(*partidas, terminada=False, generada="2027-01-15T17:00:00Z"):
    """Lo que contesta GRID al preguntar por una serie."""
    return {"data": {"seriesState": {"finished": terminada, "updatedAt": generada, "games": list(partidas)}}}


def en_un_minuto(horas):
    """Cuántas peticiones ha habido, como mucho, en 60 segundos seguidos."""
    return max(sum(desde <= hora < desde + 60 for hora in horas) for desde in horas)


def crear_tablas(carpeta, completados):
    """Lo justo de las tablas para contar lo que se completa. Cada fila: parche, partida, campeón, rol, ms y objeto."""
    with duckdb.connect() as bd:
        bd.execute(
            """CREATE TABLE completados (
                parche VARCHAR, partida VARCHAR, campeon VARCHAR, rol VARCHAR, ms INTEGER, objeto INTEGER,
                lado VARCHAR DEFAULT 'A', fecha TIMESTAMPTZ DEFAULT '2026-12-10 00:00:00+00'
            )"""
        )
        bd.executemany(
            "INSERT INTO completados (parche, partida, campeon, rol, ms, objeto) VALUES (?, ?, ?, ?, ?, ?)", completados
        )
        for tabla in ("completados", "features"):
            (carpeta / tabla).mkdir(parents=True, exist_ok=True)
            for (parche,) in bd.execute("SELECT DISTINCT parche FROM completados").fetchall():
                filas = bd.sql(f"SELECT * FROM completados WHERE parche = '{parche}'")
                filas.write_parquet(str(carpeta / tabla / f"{parche}.parquet"))


ARBOLES_DE_PRUEBA = {"learning_rate": 0.3, "max_leaf_nodes": 8, "min_samples_leaf": 5, "l2_regularization": 1.0}


def procesar_partidas(carpeta, partidas):
    """Las tablas de esas partidas, dadas como parche y datos, una por hora."""
    for n, (parche, datos) in enumerate(partidas):
        inicio = 1_793_620_800_000 + n * 60 * MINUTO
        descargar(carpeta / "crudas", f"EUW1_{n:03}", datos, parche=parche, inicio=inicio)
    with pytest.MonkeyPatch.context() as cambios:
        cambios.setattr(tablas.catalogos, "cargar", lambda parche: CATALOGO)
        cambios.setattr(tablas, "INVENTARIOS_CORRECTOS", 0)  # aquí no se comprueba la reconstrucción
        parches = list(dict.fromkeys(parche for parche, _ in partidas))
        tablas.procesar(parches, carpeta / "crudas", carpeta / "tablas", avisar=lambda _: None)
    return carpeta / "tablas"


def guardar_modelo(carpeta, origen, parche="16.24", arboles=40):
    """Un modelo entrenado en un momento con esas tablas."""
    with pytest.MonkeyPatch.context() as cambios:
        cambios.setattr(modelo.catalogos, "cargar", lambda parche: CATALOGO)
        cambios.setattr(modelo, "ARBOLES", ARBOLES_DE_PRUEBA)
        cambios.setattr(modelo, "ELEGIDOS", modelo.Ajustes(peso=2, arboles=arboles))
        return modelo.guardar(parche, origen, carpeta)
