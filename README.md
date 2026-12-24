# item-race

Durante partidas profesionales de League of Legends, predice el siguiente objeto que completará cada campeón y muestra cuánto oro le falta para terminarlo, junto al de su rival de línea.

Proyecto de portfolio, no comercial y sin ningún uso en apuestas. Está en construcción.

## In English

During professional League of Legends matches, item-race predicts the next item each champion will complete and shows how much gold they still need to finish it, next to their lane opponent.

This is a non-commercial portfolio project in data and machine learning engineering, with no use in betting. It is a work in progress: so far it builds the catalog of completed items for each patch, downloads ranked matches from the Riot Games API, turns them into training tables and measures how often a baseline gets the next item right. The rest of the documentation is in Spanish.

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
uv run item-race procesar 16.23 16.24            # las convierte en tablas para entrenar
uv run item-race evaluar 16.24                   # mide cuánto acierta el baseline en un parche
```

Los datos se guardan en `data/` y no se vuelven a pedir. El catálogo no necesita clave.

Las clasificatorias son de EUW, empezando por Challenger, y necesitan la de Riot. Sus límites dan para unas 1.300 partidas por hora. Si la descarga se corta o la clave caduca, repite la orden y seguirá donde estaba.

`procesar` crea tres tablas en `data/tablas/`, con un fichero Parquet por parche:

| Tabla | Una fila por | Contenido |
|---|---|---|
| `estado` | jugador e instante | Oro, experiencia e inventario |
| `completados` | objeto completado | Quién lo completó y cuándo |
| `features` | jugador e instante | Lo que verán los modelos y lo que tienen que predecir |

- **Oro restante:** el precio del objeto, menos los componentes que ya tiene el jugador y el oro que lleva sin gastar.
- **Equipos:** `A` es el azul y `B`, el rojo.
- **Instantes:** hay uno por minuto de partida, que es lo que da Riot.
- **Inventario:** Riot no lo da durante la partida, así que se reconstruye con las compras, las ventas y las anulaciones. Si al final coincide con el de Riot en menos del 99,5 % de los jugadores, la orden falla y no cambia las tablas.

`evaluar` ajusta el baseline, mide cuánto acierta el siguiente objeto y guarda el informe en `data/informes/`. Necesita las tablas del parche y de alguno anterior.

- **Baseline:** la frecuencia con que ese campeón completa cada objeto en su rol, contando por separado el primero, el segundo, el tercero y los demás. Se multiplica por la parte del precio que el jugador ya tiene en componentes. Las partidas del parche actual pesan más.
- **Bloques:** las partidas se reparten por parche y fecha. Los ajustes se eligen con el parche anterior, y se mide en la segunda mitad del actual, siempre con partidas posteriores a las usadas para ajustar.
- **Informe:** log loss, aciertos, calibración y error del oro restante, con intervalos al 95 % y desglosados por momento, rol y parche.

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
