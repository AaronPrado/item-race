"""El catálogo separa los objetos completados del resto y detecta qué cambia entre dos parches."""

import json

import httpx
import pytest
from pydantic import ValidationError

from item_race import catalogo, cli
from item_race.catalogo import ParcheDesconocido, cargar, comparar, interpretar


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


ESPADA = {"1036": objeto("Espada", 350, a=[3031])}
FILO = {"3031": objeto("Filo", 3500, de=[1036])}


def test_un_objeto_completado():
    resultado = interpretar(fichero(ESPADA | FILO))
    assert resultado.version == "16.24.1"
    assert list(resultado.completados) == [3031]
    filo = resultado.completados[3031]
    assert (filo.nombre, filo.precio, filo.componentes) == ("Filo", 3500, (1036,))
    assert set(resultado.objetos) == {1036, 3031}


@pytest.mark.parametrize(
    ("identificador", "candidato", "completado"),
    [
        ("4000", objeto("Justo en el límite", 2000, de=[1036]), True),
        ("4000", objeto("Barato", 1999, de=[1036]), False),
        ("4000", objeto("Sin receta", 3000), False),
        ("4000", objeto("No se compra", 3000, de=[1036], comprable=False), False),
        ("4000", objeto("De otro mapa", 3000, de=[1036], grieta=False), False),
        ("4000", objeto("Botas", 3000, de=[1036], etiquetas=["Boots"]), False),
        ("4000", objeto("Componente de uno que se compra", 3000, de=[1036], a=[3031]), False),
        ("324000", objeto("Copia de otro modo", 3000, de=[1036]), False),
    ],
    ids=lambda valor: valor["name"] if isinstance(valor, dict) else "",
)
def test_que_cuenta_como_completado(identificador, candidato, completado):
    resultado = interpretar(fichero(ESPADA | FILO | {identificador: candidato}))
    assert (int(identificador) in resultado.completados) is completado


def test_una_transformacion_es_el_mismo_objeto():
    manamune = {"3004": objeto("Manamune", 2900, de=[1036], a=[3042])}
    muramana = {"3042": objeto("Muramana", 2900, comprable=False, viene_de=3004)}
    apoyo = {"3865": objeto("Atlas", 400), "3866": objeto("Brújula", 400, comprable=False, viene_de=3865)}
    resultado = interpretar(fichero(ESPADA | manamune | muramana | apoyo))
    assert list(resultado.completados) == [3004]
    assert resultado.transformaciones == {3042: 3004}


def test_comparar_dos_parches():
    antes = interpretar(fichero(ESPADA | FILO | {"1": objeto("Retirado", 2500, de=[1036])}, "16.24.1"))
    ahora_es_componente = {"3031": objeto("Filo", 3500, de=[1036], a=[2])}
    despues = interpretar(fichero(ESPADA | ahora_es_componente | {"2": objeto("Nuevo", 3600, de=[3031])}, "17.1.1"))
    cambios = comparar(antes, despues)
    assert [o.nombre for o in cambios.altas] == ["Nuevo"]
    assert [o.nombre for o in cambios.bajas] == ["Filo", "Retirado"]
    assert cambios.precios == []


def test_comparar_detecta_los_cambios_de_precio():
    mas_barato = {"3031": objeto("Filo", 3400, de=[1036])}
    cambios = comparar(interpretar(fichero(ESPADA | FILO)), interpretar(fichero(ESPADA | mas_barato)))
    assert [(antes.precio, despues.precio) for antes, despues in cambios.precios] == [(3500, 3400)]
    assert (cambios.altas, cambios.bajas) == ([], [])


@pytest.fixture
def ddragon(monkeypatch):
    """Sustituye a Data Dragon y apunta lo que se le pide."""
    pedido = []
    respuestas = {
        "api/versions.json": json.dumps(["17.1.1", "16.24.1", "16.2.1", "lolpatch_7.20"]).encode(),
        "cdn/16.24.1/data/en_US/item.json": fichero(ESPADA | FILO),
        "cdn/16.2.1/data/en_US/item.json": fichero(ESPADA, "16.2.1"),
        "cdn/17.1.1/data/en_US/item.json": fichero(ESPADA, "17.1.1"),
    }

    def descargar(ruta):
        pedido.append(ruta)
        return respuestas[ruta]

    monkeypatch.setattr(catalogo, "_descargar", descargar)
    return pedido


@pytest.mark.parametrize(
    ("parche", "version"),
    [
        ("16.24", "16.24.1"),
        ("16.24.643.1234", "16.24.1"),  # como lo da Riot en cada partida
        ("26.24", "16.24.1"),  # como lo anuncia Riot
        ("27.01", "17.1.1"),
        ("16.2", "16.2.1"),
    ],
)
def test_reconoce_las_formas_de_escribir_un_parche(parche, version, ddragon, tmp_path):
    assert cargar(parche, tmp_path).version == version


def test_cada_parche_se_descarga_una_sola_vez(ddragon, tmp_path):
    primero = cargar("16.24", tmp_path)
    assert len(ddragon) == 2
    assert cargar("16.24", tmp_path) == primero
    assert len(ddragon) == 2


def test_no_guarda_una_respuesta_ilegible(monkeypatch, tmp_path):
    respuestas = {"api/versions.json": b'["16.24.1"]', "cdn/16.24.1/data/en_US/item.json": b"<html>Error</html>"}
    monkeypatch.setattr(catalogo, "_descargar", respuestas.__getitem__)
    with pytest.raises(ValidationError):
        cargar("16.24", tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("parche", ["16.25", "último", "../16.24", ""])
def test_un_parche_que_no_existe(parche, ddragon, tmp_path):
    with pytest.raises(ParcheDesconocido):
        cargar(parche, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_catalogo_real_de_la_16_24(pytestconfig):
    """Con los datos de Riot, que se guardan en la caché de pytest. Sin conexión se omite."""
    try:
        real = cargar("16.24", pytestconfig.cache.mkdir("ddragon"))
    except httpx.TransportError as error:
        pytest.skip(f"sin conexión con Data Dragon: {error}")
    assert len(real.completados) == 106
    nombres = {
        real.objetos[nuevo].nombre: real.objetos[original].nombre for nuevo, original in real.transformaciones.items()
    }
    assert nombres == {
        "Diadem of Songs": "Whispering Circlet",
        "Fimbulwinter": "Winter's Approach",
        "Muramana": "Manamune",
        "Seraph's Embrace": "Archangel's Staff",
    }


def test_la_orden_lista_los_completados(monkeypatch, capsys):
    manamune = {"3004": objeto("Manamune", 2900, de=[1036], a=[3042])}
    muramana = {"3042": objeto("Muramana", 2900, comprable=False, viene_de=3004)}
    parches = {"16.24": interpretar(fichero(ESPADA | manamune | muramana | FILO))}
    monkeypatch.setattr(cli, "cargar", parches.__getitem__)
    esperado = """\
Parche 16.24.1: 2 objetos completados
  3500  Filo
  2900  Manamune

Transformaciones, que cuentan como el mismo objeto: 1
  Manamune → Muramana
"""
    assert cli.main(["catalogo", "16.24"]) == 0
    assert capsys.readouterr().out == esperado


def test_la_orden_compara_dos_parches(monkeypatch, capsys):
    temporada_nueva = {"3031": objeto("Filo", 3400, de=[1036]), "2": objeto("Nuevo", 2600, de=[1036])}
    parches = {
        "16.24": interpretar(fichero(ESPADA | FILO | {"1": objeto("Retirado", 2500, de=[1036])})),
        "27.01": interpretar(fichero(ESPADA | temporada_nueva, "17.1.1")),
    }
    monkeypatch.setattr(cli, "cargar", parches.__getitem__)
    esperado = """\
Del parche 16.24.1 al 17.1.1

Altas: 1
  2600  Nuevo

Bajas: 1
  2500  Retirado

Cambios de precio: 1
  3500 → 3400  Filo
"""
    assert cli.main(["catalogo", "16.24", "27.01"]) == 0
    assert capsys.readouterr().out == esperado


def test_la_orden_explica_el_error(capsys):
    assert cli.main(["catalogo", "último"]) == 1
    assert capsys.readouterr().err == "Error: «último» no es un parche. Se escribe como 16.24 o 26.24\n"


def test_la_orden_dice_que_no_se_pudo_descargar(monkeypatch, capsys):
    def sin_conexion(parche):
        raise httpx.ConnectError("sin red", request=httpx.Request("GET", "https://ejemplo.test/versions.json"))

    monkeypatch.setattr(cli, "cargar", sin_conexion)
    assert cli.main(["catalogo", "16.24"]) == 1
    assert capsys.readouterr().err == "Error al descargar https://ejemplo.test/versions.json: sin red\n"
