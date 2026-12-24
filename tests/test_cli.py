"""Los errores previstos se explican en una línea, sin traza."""

import pytest

from item_race import cli
from item_race.riot import ClaveRechazada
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
