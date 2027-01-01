"""Los errores previstos se explican en una línea, sin traza."""

import pytest

from item_race import cli
from item_race.bloques import BloquesSolapados, PartidasInsuficientes
from item_race.config import ClaveEnUso, ClaveRechazada
from item_race.modelo import ELEGIDOS, Ficha
from item_race.tablas import InventariosIncorrectos, SinPartidas


@pytest.mark.parametrize(
    ("error", "codigo", "mensaje"),
    [(ClaveRechazada("renueva la clave"), 1, "Error: renueva la clave\n"), (KeyboardInterrupt(), 130, "Cortado\n")],
)
def test_descargar_explica_por_que_para(error, codigo, mensaje, monkeypatch, capsys):
    def fallar(_riot, parches, partidas):
        assert (parches, partidas) == (["16.23", "16.24"], 5)
        raise error

    monkeypatch.setenv("RIOT_API_KEY", "falsa")
    monkeypatch.setattr(cli, "descargar", fallar)
    assert cli.main(["descargar", "16.23", "16.24", "--partidas", "5"]) == codigo
    assert capsys.readouterr().err == mensaje


@pytest.mark.parametrize("error", [SinPartidas("no hay ninguna"), InventariosIncorrectos("no cuadran")])
def test_procesar_explica_por_que_para(error, monkeypatch, capsys):
    def fallar(parches):
        assert parches == ["16.23", "16.24"]
        raise error

    monkeypatch.setattr(cli, "procesar", fallar)
    assert cli.main(["procesar", "16.23", "16.24"]) == 1
    assert capsys.readouterr().err == f"Error: {error}\n"


@pytest.mark.parametrize("error", [PartidasInsuficientes("faltan partidas"), BloquesSolapados("se solapan")])
def test_evaluar_explica_por_que_para(error, monkeypatch, capsys):
    def fallar(parche):
        assert parche == "16.24"
        raise error

    monkeypatch.setattr("item_race.informe.generar", fallar)
    assert cli.main(["evaluar", "16.24"]) == 1
    assert capsys.readouterr().err == f"Error: {error}\n"


def test_entrenar_dice_con_cuantas_partidas(monkeypatch, capsys):
    ficha = Ficha("16.24", "", {"16.23": 3, "16.24": 2}, ELEGIDOS, (), "")
    monkeypatch.setattr("item_race.modelo.guardar", lambda parche: ficha)
    assert cli.main(["entrenar", "16.24"]) == 0
    primera, segunda = capsys.readouterr().out.splitlines()
    assert primera == "Entrenado con 5 clasificatorias, 2 de la 16.24"
    assert segunda.endswith("16.24.joblib")


@pytest.mark.parametrize(("opciones", "tipo"), [([], "ESPORTS"), (["--prueba"], "LOOPFEED")])
def test_directo_sigue_las_series_de_ese_tipo(opciones, tipo, monkeypatch, capsys):
    monkeypatch.setenv("GRID_API_KEY", "falsa")
    monkeypatch.setattr("item_race.directo.seguir", lambda grid, pedido: print(pedido))
    assert cli.main(["directo", *opciones]) == 0
    assert capsys.readouterr().out == f"{tipo}\nPeticiones a GRID: 0\n"


def test_directo_explica_por_que_para(monkeypatch, capsys):
    def fallar(_grid, _tipo):
        raise ClaveEnUso("ya hay otro en marcha")

    monkeypatch.setenv("GRID_API_KEY", "falsa")
    monkeypatch.setattr("item_race.directo.seguir", fallar)
    assert cli.main(["directo"]) == 1
    assert capsys.readouterr().err == "Error: ya hay otro en marcha\n"


@pytest.mark.parametrize(("opciones", "simulada"), [([], False), (["--simulada"], True)])
def test_pagina_solo_simula_si_se_pide(opciones, simulada, monkeypatch, capsys):
    monkeypatch.setattr("item_race.pagina.abrir", lambda *, simulada: print(simulada))
    assert cli.main(["pagina", *opciones]) == 0
    assert capsys.readouterr().out == f"{simulada}\n"
