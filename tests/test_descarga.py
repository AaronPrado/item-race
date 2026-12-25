"""La descarga completa cada parche, sigue tras un corte y no repite peticiones."""

import gzip
import hashlib
import json
import sqlite3
from collections import Counter

import httpx
import pytest
from pydantic import SecretStr

from item_race.config import ClaveRechazada
from item_race.descarga import POR_JUGADOR, descargar
from item_race.parches import ventana
from item_race.riot import Riot


class ServidorFalso:
    """Imita la API de Riot. Cada jugador tiene sus partidas, y `corta_en` hace caducar la clave."""

    def __init__(self, partidas, corta_en=None):
        self.partidas = partidas
        self.corta_en = corta_en
        self.pedidas = Counter()
        self.total = 0

    def __call__(self, peticion):
        self.total += 1
        if self.total == self.corta_en:
            return httpx.Response(403)
        partes = peticion.url.path.split("/")
        if "league" in partes:
            division = partes[4].removesuffix("leagues")
            jugadores = {p["jugador"] for p in self.partidas.values() if p["division"] == division}
            return httpx.Response(200, json={"entries": [{"puuid": j} for j in sorted(jugadores)]})
        if "by-puuid" in partes:
            self.pedidas[partes[-2]] += 1
            desde, hasta = (int(peticion.url.params[c]) * 1000 for c in ("startTime", "endTime"))
            suyas = [i for i, p in self.partidas.items() if p["jugador"] == partes[-2] and desde <= p["inicio"] < hasta]
            return httpx.Response(200, json=suyas)
        identificador = partes[5]
        self.pedidas["/".join(partes[5:])] += 1
        datos = self.partidas[identificador]
        if partes[-1] == "timeline":
            return httpx.Response(200, json={"de": identificador}) if datos["timeline"] else httpx.Response(404)
        if datos["rota"]:
            return httpx.Response(200, json={"metadata": {}})
        info = {
            "gameVersion": datos["version"],
            "gameDuration": datos["duracion"],
            "gameStartTimestamp": datos["inicio"],
        }
        return httpx.Response(200, json={"metadata": {"matchId": identificador}, "info": info})

    def cliente(self):
        return Riot(SecretStr("falsa"), transporte=httpx.MockTransport(self), dormir=lambda _: None)


def partidas_de(jugador, cuantas, parche="16.24", **cambios):
    inicio = int(ventana(parche)[0].timestamp() * 1000)
    base = {
        "jugador": jugador,
        "division": "challenger",
        "version": f"{parche}.1.1",
        "duracion": 1800,
        "timeline": True,
        "rota": False,
    }
    return {f"{jugador}_{parche}_{n}": base | {"inicio": inicio + n * 3_600_000} | cambios for n in range(cuantas)}


def ficheros(carpeta):
    return {f.name.removesuffix(".json.gz") for f in carpeta.rglob("*.json.gz")}


def manifiesto(carpeta):
    with sqlite3.connect(carpeta / "manifiesto.sqlite") as bd:
        bd.row_factory = sqlite3.Row
        filas = {fila["id"]: dict(fila) for fila in bd.execute("SELECT * FROM partidas")}
    bd.close()
    return filas


def test_completa_cada_parche(tmp_path):
    servidor = ServidorFalso(partidas_de("ana", 8) | partidas_de("leo", 8) | partidas_de("ana", 8, "16.23"))
    avisos = []
    descargar(servidor.cliente(), ["16.23", "26.24"], 6, tmp_path, avisos.append)
    assert (len(ficheros(tmp_path / "16.23")), len(ficheros(tmp_path / "16.24"))) == (6, 6)
    assert avisos == ["16.23: 6 partidas de 6", "16.24: 6 partidas de 6"]
    assert {fila["descarte"] for fila in manifiesto(tmp_path).values()} == {None}  # no pide las de otras fechas


def test_empieza_por_la_division_mas_alta(tmp_path):
    servidor = ServidorFalso(partidas_de("leo", 5, division="master") | partidas_de("ana", 3))
    descargar(servidor.cliente(), ["16.24"], 4, tmp_path)
    assert Counter(fila["jugador"] for fila in manifiesto(tmp_path).values()) == {"ana": 3, "leo": 1}


def test_guarda_lo_que_llega_y_lo_anota(tmp_path):
    servidor = ServidorFalso(partidas_de("ana", 1))
    descargar(servidor.cliente(), ["16.24"], 1, tmp_path)
    contenido = gzip.decompress((tmp_path / "16.24" / "ana_16.24_0.json.gz").read_bytes())
    datos = json.loads(contenido)
    assert datos["partida"]["metadata"]["matchId"] == "ana_16.24_0"
    assert datos["timeline"] == {"de": "ana_16.24_0"}
    assert manifiesto(tmp_path)["ana_16.24_0"] == {
        "id": "ana_16.24_0",
        "parche": "16.24",
        "jugador": "ana",
        "inicio": datos["partida"]["info"]["gameStartTimestamp"],
        "duracion": 1800,
        "sha256": hashlib.sha256(contenido).hexdigest(),
        "descarte": None,
    }


def test_repetirla_no_pide_nada(tmp_path):
    servidor = ServidorFalso(partidas_de("ana", 8))
    descargar(servidor.cliente(), ["16.24"], 5, tmp_path)
    antes = servidor.total
    descargar(servidor.cliente(), ["16.24"], 5, tmp_path)
    assert servidor.total == antes


@pytest.mark.parametrize("corta_en", range(3, 30, 4))
def test_sigue_donde_se_corto(corta_en, tmp_path):
    partidas = partidas_de("ana", 9) | partidas_de("leo", 9) | partidas_de("mar", 9)
    primero = ServidorFalso(partidas, corta_en)
    with pytest.raises(ClaveRechazada):
        descargar(primero.cliente(), ["16.24"], 20, tmp_path)
    guardadas = ficheros(tmp_path)
    segundo = ServidorFalso(partidas)
    descargar(segundo.cliente(), ["16.24"], 20, tmp_path)
    assert len(ficheros(tmp_path)) == 20
    assert guardadas <= ficheros(tmp_path)
    assert not guardadas & set(segundo.pedidas)
    assert list(tmp_path.rglob("*.tmp")) == []


def test_descarta_lo_que_no_sirve_y_no_lo_vuelve_a_pedir(tmp_path):
    malas = (
        partidas_de("corta", 1, duracion=899)
        | partidas_de("vieja", 1, version="16.23.9.9")
        | partidas_de("muda", 1, timeline=False)
        | partidas_de("nula", 1, version="", duracion=0)
        | partidas_de("rota", 1, rota=True)
    )
    servidor = ServidorFalso(malas | partidas_de("ana", 3))
    descargar(servidor.cliente(), ["16.24"], 10, tmp_path)
    descargar(servidor.cliente(), ["16.24"], 10, tmp_path)
    motivos = {fila["jugador"]: fila["descarte"] for fila in manifiesto(tmp_path).values()}
    assert motivos == {
        "corta": "corta",
        "vieja": "otro parche",
        "muda": "sin timeline",
        "nula": "corta",
        "rota": "ilegible",
        "ana": None,
    }
    assert {veces for pedida, veces in servidor.pedidas.items() if "_" in pedida} == {1}
    assert "corta_16.24_0/timeline" not in servidor.pedidas


def test_ningun_jugador_domina_los_datos(tmp_path):
    servidor = ServidorFalso(partidas_de("vicio", 60) | partidas_de("ana", 4))
    descargar(servidor.cliente(), ["16.24"], 50, tmp_path)
    descargar(servidor.cliente(), ["16.24"], 50, tmp_path)
    filas = manifiesto(tmp_path).values()
    assert Counter(fila["jugador"] for fila in filas) == {"vicio": POR_JUGADOR, "ana": 4}
    assert servidor.pedidas["vicio"] == 1  # ya dio todas las suyas: no se vuelve a pedir su lista
    inicios = [fila["inicio"] for fila in filas if fila["jugador"] == "vicio"]
    assert max(inicios) - min(inicios) > 24 * 3_600_000  # repartidas, no las diez seguidas más recientes
