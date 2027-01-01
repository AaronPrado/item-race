# item-race

Durante partidas profesionales de League of Legends, predice el siguiente objeto que completará cada campeón y muestra cuánto oro le falta para terminarlo, junto al de su rival de línea.

Proyecto de portfolio, no comercial y sin ningún uso en apuestas. Está en construcción: ya enseña en directo lo que predice un modelo entrenado con clasificatorias, y falta medirlo con la temporada nueva.

## In English

During professional League of Legends matches, item-race predicts the next item each champion will complete and shows how much gold they still need to finish it, next to their lane opponent.

This is a non-commercial portfolio project in data and machine learning engineering, with no use in betting. It is a work in progress: so far it builds the catalog of completed items for each patch, downloads ranked matches from the Riot Games API, turns them into training tables and trains a model that scores every item a champion does not own yet, including items it has never seen. A report compares it with a frequency baseline on later matches. It also follows live professional matches through GRID and shows the model's predictions on a local page. Measuring it on the new season is still missing. To see the page without any API key, with a simulated match, run `uv run item-race pagina --simulada`. The rest of the documentation is in Spanish.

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
uv run item-race evaluar 16.24                   # compara el modelo con el baseline en un parche
uv run item-race entrenar 16.24                  # entrena el modelo que usa «directo»
uv run item-race directo                         # sigue las partidas profesionales de hoy
uv run item-race directo --prueba                # o unas viejas que GRID repite en bucle
uv run item-race pagina                          # enseña lo que predice «directo»
uv run item-race pagina --simulada               # o una partida inventada, sin claves ni datos
```

Los datos se guardan en `data/`. El catálogo y las clasificatorias no se vuelven a pedir. El catálogo no necesita clave.

Las clasificatorias son de EUW, empezando por Challenger, y necesitan la de Riot. Sus límites dan para unas 1.300 partidas por hora. Si la descarga se corta o la clave caduca, repite la orden y seguirá donde estaba.

`procesar` crea tres tablas en `data/tablas/`, con un fichero Parquet por parche:

| Tabla | Una fila por | Contenido |
|---|---|---|
| `estado` | jugador e instante | Oro, experiencia e inventario |
| `completados` | objeto completado | Quién lo completó y cuándo |
| `features` | jugador e instante | Lo que ve el modelo, con los cinco campeones enemigos, y lo que tiene que predecir |

- **Oro restante:** el precio del objeto, menos los componentes que ya tiene el jugador y el oro que lleva sin gastar.
- **Equipos:** `A` es el azul y `B`, el rojo.
- **Instantes:** hay uno por minuto de partida, que es lo que da Riot.
- **Inventario:** Riot no lo da durante la partida, así que se reconstruye con las compras, las ventas y las anulaciones. Si al final coincide con el de Riot en menos del 99,5 % de los jugadores, la orden falla y no cambia las tablas.

`evaluar` entrena el modelo y el baseline, mide cuánto acierta cada uno el siguiente objeto y guarda el informe en `data/informes/`. Necesita las tablas del parche y de alguno anterior. Tarda unos 15 minutos, porque entrena el modelo nueve veces para hacer todas las comparaciones.

- **Modelo:** puntúa cada objeto que el campeón aún no tiene y reparte el 100 % entre todos. Tiene en cuenta su precio y para qué sirve, lo que el jugador ya ha comprado, lo que le falta, con qué frecuencia lo completa ese campeón en su rol y los cinco campeones enemigos. No sabe de qué objeto se trata, sino cómo es, así que también puede predecir los que estrene un parche. Son árboles de scikit-learn.
- **Baseline:** la frecuencia con que ese campeón completa cada objeto en su rol, contando por separado el primero, el segundo, el tercero y los demás. Se multiplica por la parte del precio que el jugador ya tiene en componentes. Sirve para saber cuánto aporta el modelo.
- **Bloques:** las partidas se reparten por parche y fecha. Los ajustes se eligen con el parche anterior, y se mide en la segunda mitad del actual, siempre con partidas posteriores a las usadas para entrenar. Las del parche actual pesan más.
- **Informe:** log loss, aciertos, calibración y error del oro restante, con intervalos al 95 % y desglosados por momento, rol y parche. Mide también cuánto aporta la composición rival, qué pasa con un objeto que no ha visto y con un parche recién salido.
- **MLflow, opcional:** con `uv sync --group entrenar`, cada evaluación queda registrada en `data/mlflow/` para comparar versiones. No envía estadísticas de uso.

En la segunda mitad de la 16.24, con 1.000 clasificatorias y 27.111 objetos completados:

| | Modelo | Baseline | Diferencia, con su intervalo al 95 % |
|---|---|---|---|
| Log loss | 0,798 | 1,075 | −0,277 (−0,286 a −0,269) |
| Acierta el siguiente objeto | 74,2 % | 66,9 % | +7,2 puntos (+7,0 a +7,5) |
| Está entre los tres primeros | 92,8 % | 89,4 % | +3,4 puntos (+3,2 a +3,6) |
| Acierta un objeto que no ha visto nunca | 35,4 % | 0 % | +35,4 puntos (+34,7 a +36,1) |

- **Composición rival:** aporta poco, pero no es ruido. Baja el log loss 0,016 y sube el acierto 0,3 puntos.
- **Dónde falla más:** justo después de completar un objeto acierta el 61 %, y en el último minuto antes de completar el siguiente, el 90 %.
- **Objeto no visto:** se quitan del entrenamiento los ocho más completados, como si los estrenara el parche, y se mide cuando el siguiente es uno de ellos. Cuando es otro, el modelo también supera al baseline.
- **Límite:** está medido solo en clasificatorias. No se sabe cuánto acierta en partidas profesionales.

`entrenar` entrena el modelo con todas las partidas de las tablas y lo guarda en `data/modelos/`, con una ficha en JSON que dice con qué partidas y ajustes se ha hecho. El parche es el de las partidas que se van a predecir, y sus clasificatorias pesan más. Hay que repetirlo al descargar más partidas, al salir un parche y al cambiar de versión de scikit-learn.

`directo` busca las series profesionales que empiezan en las 12 horas siguientes, pide a GRID cómo va cada una cada 10 segundos y predice el siguiente objeto de cada campeón. Acaba cuando terminan todas, salvo con `--prueba`: esas no terminan, y hay que cortarla con Ctrl+C. Necesita la clave de GRID, un modelo entrenado y Linux o macOS; en Windows funciona con WSL.

- **Modelo:** usa el entrenado para el parche en el que se juega. Si no lo hay, el del último parche, con los objetos y los precios del que se juega.
- **Acierto:** solo está medido en clasificatorias. GRID no permite evaluar modelos con sus datos sin una aprobación escrita.
- **Predicciones:** la última de cada partida queda en `data/directo/predicciones.sqlite`, con los tres objetos más probables de cada campeón, su probabilidad y su oro restante.
- **Retraso:** GRID da las partidas unos cinco minutos después de que ocurran.
- **Si se corta:** repite la orden y seguirá donde estaba. También puede empezar con la partida a medias.
- **Respuestas de GRID:** se guardan en `data/raw/grid/` para poder continuar tras un corte, y se borran al terminar la serie. Si no vuelves a ejecutar la orden, hay que borrarlas a mano.
- **Límites:** GRID admite 6 peticiones por minuto y serie, así que no puede haber dos `directo` a la vez.
- **Objetos:** GRID no avisa de las compras. Un objeto cuenta como completado si sigue en el inventario 10 segundos después.

`pagina` enseña lo que publica `directo`, que tiene que estar en marcha en otra terminal. Escribe la dirección que hay que abrir en el navegador, y se corta con Ctrl+C.

- **Qué se ve:** los cinco pares de rivales de línea de cada partida en juego. De cada campeón, sus tres objetos más probables, con su probabilidad y el oro que le falta para cada uno. Se actualiza sola cada 10 segundos.
- **Oro que falta:** es un cálculo. No predice cuál de los dos rivales completará antes su objeto.
- **Retraso:** el tiempo que ha pasado desde lo que se ve.
- **Datos viejos:** si pasan más de 30 segundos sin nada nuevo, avisa de que `directo` se ha parado o GRID no contesta.
- **Partida simulada:** con `--simulada` no hacen falta claves ni datos. Los objetos y sus precios son los de la 16.24, y todo lo demás es inventado. Entre los minutos 16 y 17 no llegan datos, para que se vea el aviso.
- **Solo en tu equipo:** no acepta conexiones de otros, porque Riot no permite una demo pública con una clave personal.

## Comprobaciones

GitHub Actions pasa estas mismas y busca claves en todo el historial. La primera instala también MLflow, que `ty` necesita para revisar el registro:

```bash
uv sync --group entrenar
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pytest
```

## Aviso legal

item-race and any product on it are not endorsed or sponsored by Riot Games or GRID.

item-race isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

item-race was created under Riot Games' "Legal Jibber Jabber" policy using assets owned by Riot Games. Riot Games does not endorse or sponsor this project.

El logo de GRID es suyo y la licencia de este repositorio no lo cubre. Está en `src/item_race/logo_grid.svg` solo para el aviso que GRID exige junto a sus datos.
