# item-race

Durante partidas profesionales de League of Legends, predice para cada campeón:

1. Su siguiente objeto completado.
2. La probabilidad de que lo termine antes que su rival de línea.

Proyecto de portfolio, no comercial y sin ningún uso en apuestas. Está en construcción.

## In English

During professional League of Legends matches, item-race predicts for each champion:

1. The next item they will complete.
2. The probability that they finish it before their lane opponent.

This is a non-commercial portfolio project in data and machine learning engineering, with no use in betting. It is a work in progress: so far it builds the catalog of completed items for each patch and downloads ranked matches from the Riot Games API. The rest of the documentation is in Spanish.

## Instalación

Hace falta [uv](https://docs.astral.sh/uv/getting-started/installation/), que se encarga también de Python.

```bash
uv sync
uv run pre-commit install
```

La segunda orden activa la revisión de claves antes de cada commit. El primero tarda algo más, porque descarga y compila gitleaks.

Para usar las API, copia `.env.example` en `.env` y rellena las claves. Los tests no las necesitan.

## Uso

```bash
uv run item-race catalogo 16.24                  # objetos completados de un parche
uv run item-race catalogo 16.20 16.24            # qué cambia de un parche a otro
uv run item-race descargar 16.23 16.24           # 2.000 clasificatorias de cada parche
uv run item-race descargar 16.24 --partidas 100  # o las que se pidan
```

Los datos se guardan en `data/` y no se vuelven a pedir. El catálogo no necesita clave.

Las clasificatorias son de EUW, empezando por Challenger, y necesitan la de Riot. Sus límites dan para unas 1.300 partidas por hora. Si la descarga se corta o la clave caduca, repite la orden y seguirá donde estaba.

## Comprobaciones

GitHub Actions pasa estas mismas y busca claves en todo el historial:

```bash
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pytest
```

## Aviso legal

item-race is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc.
