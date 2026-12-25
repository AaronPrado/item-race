"""El cliente reintenta los fallos pasajeros, para con los definitivos y no enseña la clave."""

from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from item_race.config import ClaveRechazada
from item_race.riot import INTENTOS, Riot, RiotNoResponde


def cliente(*respuestas):
    """Un cliente que recibe esas respuestas en orden, y las listas de peticiones y de esperas."""
    pendientes, peticiones, esperas = list(respuestas), [], []

    def responder(peticion):
        peticiones.append(peticion)
        respuesta = pendientes.pop(0)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    riot = Riot(SecretStr("secreto"), transporte=httpx.MockTransport(responder), dormir=esperas.append)
    return riot, peticiones, esperas


def test_devuelve_el_json_tal_como_llega():
    riot, peticiones, _ = cliente(httpx.Response(200, content=b'{"a": 1 }'))
    assert riot.partida("EUW1_1") == b'{"a": 1 }'
    assert str(peticiones[0].url) == "https://europe.api.riotgames.com/lol/match/v5/matches/EUW1_1"
    assert peticiones[0].headers["X-Riot-Token"] == "secreto"


def test_lo_que_no_existe_es_none():
    riot, _, esperas = cliente(httpx.Response(404))
    assert riot.timeline("EUW1_1") is None
    assert esperas == []


def test_espera_lo_que_pide_riot():
    riot, peticiones, esperas = cliente(httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200))
    assert riot.partida("EUW1_1") == b""
    assert esperas == [7]
    assert len(peticiones) == 2


def test_reintenta_los_fallos_pasajeros_cada_vez_mas_despacio():
    fallos = [httpx.Response(503), httpx.ConnectError("sin red"), httpx.ReadTimeout("lento"), httpx.Response(429)]
    riot, _, esperas = cliente(*fallos, httpx.Response(200))
    assert riot.partida("EUW1_1") == b""
    assert esperas == [1, 2, 4, 8]


def test_se_rinde_tras_varios_intentos():
    riot, peticiones, esperas = cliente(*[httpx.Response(500)] * INTENTOS)
    with pytest.raises(RiotNoResponde):
        riot.partida("EUW1_1")
    assert len(peticiones) == INTENTOS
    assert max(esperas) == 300


@pytest.mark.parametrize("codigo", [401, 403])
def test_una_clave_caducada_para_la_descarga_y_no_se_muestra(codigo):
    riot, peticiones, _ = cliente(httpx.Response(codigo))
    with pytest.raises(ClaveRechazada) as error:
        riot.partida("EUW1_1")
    assert len(peticiones) == 1
    assert "secreto" not in str(error.value)


def test_no_sigue_redirecciones_porque_reenviaria_la_clave():
    riot, peticiones, _ = cliente(httpx.Response(302, headers={"Location": "https://otro.test/"}), httpx.Response(200))
    with pytest.raises(httpx.HTTPStatusError):
        riot.partida("EUW1_1")
    assert len(peticiones) == 1


def test_lee_los_jugadores_de_una_division():
    riot, peticiones, _ = cliente(
        httpx.Response(200, json={"tier": "CHALLENGER", "entries": [{"puuid": "a"}, {"puuid": "b"}]})
    )
    assert riot.jugadores("challenger") == ["a", "b"]
    assert peticiones[0].url.host == "euw1.api.riotgames.com"


def test_pide_solo_las_clasificatorias_entre_dos_fechas():
    riot, peticiones, _ = cliente(httpx.Response(200, json=["EUW1_2", "EUW1_1"]))
    desde, hasta = datetime(2026, 12, 9, tzinfo=UTC), datetime(2026, 12, 10, tzinfo=UTC)
    assert riot.ids_de_partidas("ana", desde, hasta) == ["EUW1_2", "EUW1_1"]
    assert dict(peticiones[0].url.params) == {
        "queue": "420",
        "startTime": "1796774400",
        "endTime": "1796860800",
        "count": "100",
    }


def test_respeta_los_limites_de_cada_servidor():
    riot, _, esperas = cliente(*[httpx.Response(200, content=b'{"entries": []}')] * 102)
    for _ in range(20):
        riot.partida("EUW1_1")
    assert esperas == []
    for _ in range(81):
        riot.partida("EUW1_1")
    assert 1 < esperas[0] <= 1.2  # la 21 espera a que pase el segundo
    assert 115 < esperas[-1] <= 121  # la 101, a que pasen los dos minutos
    hechas = len(esperas)
    riot.jugadores("challenger")  # va a otro servidor, con su propia cuenta
    assert len(esperas) == hechas
