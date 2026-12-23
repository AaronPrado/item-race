# item-race

Durante partidas profesionales de League of Legends, predice para cada campeón:

1. Su siguiente objeto completado.
2. La probabilidad de que lo termine antes que su rival de línea.

Proyecto de portfolio, no comercial y sin ningún uso en apuestas. Está en construcción.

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
uv run item-race catalogo 16.24        # objetos completados de un parche
uv run item-race catalogo 16.20 16.24  # qué cambia de un parche a otro
```

Los datos se descargan la primera vez y se guardan en `data/`. No hacen falta claves.

## Comprobaciones

GitHub Actions pasa estas mismas y busca claves en todo el historial:

```bash
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pytest
```
