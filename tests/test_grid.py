"""El cliente de GRID respeta los límites, distingue los fallos y no enseña ni la clave ni lo que recibe."""

import json
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from simulacion import SIN_ESTADO, en_un_minuto, foto, respuesta

from item_race.config import ClaveRechazada
from item_race.grid import CENTRAL, DE_PRUEBA, ESTADO, Grid, GridNoResponde, Programada

HOY, MANANA = datetime(2027, 1, 15, tzinfo=UTC), datetime(2027, 1, 16, tzinfo=UTC)


class Reloj:
    """Solo avanza cuando alguien duerme."""

    ahora = 0.0

    def __call__(self):
        return self.ahora

    def dormir(self, segundos):
        self.ahora += segundos


def cliente(*respuestas):
    """Un cliente que recibe esas respuestas en orden, repitiendo la última, y a qué hora hace cada petición."""
    pendientes, peticiones, reloj = list(respuestas), [], Reloj()

    def responder(peticion):
        peticiones.append((reloj.ahora, peticion))
        una = pendientes.pop(0) if len(pendientes) > 1 else pendientes[0]
        if isinstance(una, Exception):
            raise una
        return una if isinstance(una, httpx.Response) else httpx.Response(200, json=una)

    grid = Grid(SecretStr("secreto"), transporte=httpx.MockTransport(responder), reloj=reloj, dormir=reloj.dormir)
    return grid, peticiones


def rechazo(tipo, detalle="UNKNOWN", datos=None):
    """Como contesta GRID cuando no da lo que se le pide: con un 200."""
    extension = {"errorType": tipo, "errorDetail": detalle}
    return {"errors": [{"message": "secreto", "extensions": extension}], "data": datos}


def series(*identificadores):
    nodos = [{"node": {"id": i, "startTimeScheduled": "2027-01-15T16:00:00Z"}} for i in identificadores]
    return {"data": {"allSeries": {"edges": nodos}}}


def variables(peticion):
    return json.loads(peticion.content)["variables"]


def test_devuelve_el_estado_tal_como_llega():
    contenido = json.dumps(respuesta(foto()), indent=3).encode()
    grid, peticiones = cliente(httpx.Response(200, content=contenido))
    assert grid.estado("7") == contenido
    [(_, peticion)] = peticiones
    assert (str(peticion.url), peticion.headers["x-api-key"], variables(peticion)) == (
        ESTADO,
        "secreto",
        {"serie": "7"},
    )


def test_una_serie_sin_estado_es_none():
    grid, _ = cliente(SIN_ESTADO)
    assert grid.estado("7") is None


def test_busca_las_series_de_un_tipo_entre_dos_fechas():
    grid, peticiones = cliente(series("7", "8"))
    a_las_cinco = datetime(2027, 1, 15, 16, tzinfo=UTC)
    assert grid.series(DE_PRUEBA, HOY, MANANA) == [Programada("7", a_las_cinco), Programada("8", a_las_cinco)]
    [(_, peticion)] = peticiones
    assert str(peticion.url) == CENTRAL
    assert variables(peticion) == {
        "filtro": {
            "titleId": "3",
            "types": ["LOOPFEED"],
            "startTimeScheduled": {"gte": "2027-01-15T00:00:00+00:00", "lte": "2027-01-16T00:00:00+00:00"},
        },
        "cuantas": 50,
        "orden": "ASC",
    }


def test_busca_las_ultimas_series_de_un_jugador():
    grid, peticiones = cliente(series("9"))
    assert [p.serie for p in grid.anteriores("j1", HOY, 4)] == ["9"]
    pedido = variables(peticiones[0][1])
    assert (pedido["cuantas"], pedido["orden"]) == (4, "DESC")
    assert pedido["filtro"] == {
        "titleId": "3",
        "types": ["ESPORTS"],
        "livePlayerIds": {"in": ["j1"]},
        "startTimeScheduled": {"lte": "2027-01-15T00:00:00+00:00"},
    }


def test_lee_el_rol_de_las_fichas_de_una_vez():
    fichas = {"j0": {"roles": [{"name": "mid"}]}, "j1": {"roles": []}, "j2": None}
    grid, peticiones = cliente({"data": fichas, "errors": [{"extensions": {"errorType": "NOT_FOUND"}}]})
    assert grid.fichas(["ana", "leo", "mar"]) == {"ana": "mid"}
    assert variables(peticiones[0][1]) == {"j0": "ana", "j1": "leo", "j2": "mar"}
    assert len(peticiones) == 1


def test_un_identificador_que_no_vale_para_una_carpeta_no_se_admite():
    grid, _ = cliente(series("../../fuera"))
    with pytest.raises(ValidationError) as error:
        grid.series(DE_PRUEBA, HOY, MANANA)
    assert "fuera" not in str(error.value)


@pytest.mark.parametrize(
    ("fallo", "explicacion"),
    [
        (httpx.ReadTimeout("secreto"), "ReadTimeout"),
        (httpx.ConnectError("secreto"), "ConnectError"),
        (httpx.Response(503, content=b"<html>secreto</html>"), "HTTP 503 sin datos"),
        (httpx.Response(302, headers={"Location": "https://otro.test/"}), "HTTP 302 sin datos"),
        (httpx.Response(200, content=b"secreto"), "HTTP 200 sin datos"),
        (rechazo("UNAVAILABLE", "ENHANCE_YOUR_CALM"), "HTTP 200 ENHANCE_YOUR_CALM"),
        (rechazo("INTERNAL", "SERVICE_ERROR", {"seriesState": None}), "HTTP 200 SERVICE_ERROR"),
    ],
)
def test_un_fallo_pasajero_dice_que_ha_pasado_y_no_que_ha_llegado(fallo, explicacion):
    grid, peticiones = cliente(fallo)
    with pytest.raises(GridNoResponde) as error:
        grid.estado("7")
    assert str(error.value) == explicacion
    assert error.value.__context__ is None or error.value.__suppress_context__  # ni la traza enseña el original
    assert len(peticiones) == 1  # ni sigue la redirección, que reenviaría la clave


def test_una_clave_rechazada_se_distingue_de_un_fallo_pasajero():
    grid, _ = cliente(rechazo("UNAUTHENTICATED"))
    with pytest.raises(ClaveRechazada, match="GRID_API_KEY") as error:
        grid.series(DE_PRUEBA, HOY, MANANA)
    assert "secreto" not in str(error.value)


def test_cada_serie_tiene_su_turno():
    grid, peticiones = cliente(SIN_ESTADO)
    for _ in range(20):
        for serie in ("7", "8", "9"):
            grid.estado(serie)
    for serie in ("7", "8", "9"):
        horas = [hora for hora, peticion in peticiones if variables(peticion) == {"serie": serie}]
        assert en_un_minuto(horas) == 6
        assert horas[-1] < 20 * 10.3  # y no espera de más


def test_respeta_los_limites_de_cada_api():
    grid, peticiones = cliente(SIN_ESTADO)
    for serie in range(400):
        grid.estado(str(serie))
    assert en_un_minuto([hora for hora, _ in peticiones]) == 180
    grid, peticiones = cliente(series())
    for _ in range(50):
        grid.series(DE_PRUEBA, HOY, MANANA)
    assert en_un_minuto([hora for hora, _ in peticiones]) == 20
