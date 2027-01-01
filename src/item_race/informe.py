"""Informe de una evaluación, en Markdown."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC
from pathlib import Path
from typing import NamedTuple

from item_race import tablas
from item_race.bloques import Bloques
from item_race.calibracion import Calibracion
from item_race.config import RAIZ
from item_race.estado import NOMBRE_DE_ROL
from item_race.evaluacion import ARBOLES, MEZCLAS, MINIMOS, SIN_PESO, TANDAS, Evaluacion, Grupo, Pareja, evaluar
from item_race.metricas import REMUESTREOS, TRAMO_MINIMO, Medida, Resumen, Tramo
from item_race.modelo import Ajustes

CARPETA = RAIZ / "data" / "informes"


class _Formato(NamedTuple):
    decimales: int
    escala: int = 1
    unidad: str = ""
    unidad_al_restar: str = ""

    def numero(self, valor: float, signo: str = "") -> str:
        texto = f"{valor * self.escala:{signo}z,.{self.decimales}f}"
        if signo and float(texto.replace(",", "")) == 0:
            texto = texto.removeprefix("+")
        return texto.translate(str.maketrans(",.-", ".,−"))

    def medida(self, medida: Medida) -> str:
        return self._con_intervalo(medida, self.unidad, "")

    def diferencia(self, medida: Medida) -> str:
        return self._con_intervalo(medida, self.unidad_al_restar, "+")

    def _con_intervalo(self, medida: Medida, unidad: str, signo: str) -> str:
        valor, bajo, alto = (self.numero(n, signo) for n in (medida.valor, *medida.intervalo))
        return f"{valor}{unidad} ({bajo} a {alto})"


ENTERO = _Formato(0)
DECIMAL = _Formato(3)
CUATRO_DECIMALES = _Formato(4)  # para comparar ajustes, que se diferencian en milésimas
PORCENTAJE = _Formato(1, 100, " %", " puntos")

METRICAS = {  # en el orden de `Resumen`
    "Log loss": DECIMAL,
    "Acierta el primero": PORCENTAJE,
    "Está entre los tres primeros": PORCENTAJE,
    "Error de calibración (ECE)": PORCENTAJE,
    "Error del oro restante, de media": _Formato(1),
    "Error del oro restante si falla, mediana": ENTERO,
}
USOS = {  # en el orden de `Bloques`
    "Ajuste": "Entrenar lo que se usa para elegir y para calibrar",
    "Selección": "Elegir el peso del parche actual y cuántos árboles, y los ajustes del baseline",
    "Calibración": "Corregir las probabilidades, si mejora el log loss",
    "Reajuste": "Entrenar lo que se mide, junto con todas las anteriores",
    "Prueba": "Medir",
}


def generar(
    parche: str, origen: Path = tablas.CARPETA, destino: Path = CARPETA, avisar: Callable[[str], None] = print
) -> Evaluacion:
    """Evalúa el modelo y el baseline en un parche y guarda el informe. Con las mismas tablas sale siempre el mismo."""
    evaluacion = evaluar(parche, origen, avisar)
    fichero = ruta(evaluacion.parche, destino)
    destino.mkdir(parents=True, exist_ok=True)
    fichero.write_text(redactar(evaluacion), encoding="utf-8")
    for (metrica, formato), medida, otra in zip(METRICAS.items(), *_resumenes(evaluacion.general), strict=True):
        avisar(f"{metrica}: {formato.medida(medida)}. Con el baseline: {formato.medida(otra)}")
    avisar("El modelo supera al baseline" if supera(evaluacion.general) else "El modelo NO supera al baseline")
    avisar(f"Informe completo en {fichero}")
    return evaluacion


def ruta(parche: str, carpeta: Path = CARPETA) -> Path:
    return carpeta / f"siguiente_objeto_{parche}.md"


def supera(pareja: Pareja) -> bool:
    """Si el modelo mejora el log loss y el acierto del baseline, y ninguno de los dos intervalos llega a cero."""
    suyo, otro = _resumenes(pareja)
    return (suyo.log_loss - otro.log_loss).intervalo[1] < 0 < (suyo.primero - otro.primero).intervalo[0]


def redactar(evaluacion: Evaluacion) -> str:
    parche, bloques, ajustes, recuento = evaluacion.parche, evaluacion.bloques, evaluacion.ajustes, evaluacion.recuento
    baseline, no_vistos = evaluacion.ajustes_del_baseline, evaluacion.no_vistos
    anterior = bloques.calibracion[0].parche
    anteriores = len(bloques.ajuste) + len(bloques.seleccion) + len(bloques.calibracion)
    return f"""\
# Modelo del siguiente objeto en el parche {parche}

Cuánto aciertan el modelo y el baseline el siguiente objeto que completará cada campeón. Está medido en \
{ENTERO.numero(len(bloques.prueba))} clasificatorias, con {ENTERO.numero(evaluacion.general.modelo.compras)} objetos \
completados, todas posteriores a las que se han usado para entrenar. No dice cuánto acertaría en partidas profesionales.

- **Modelo:** puntúa cada objeto que el campeón aún no tiene, según su precio, lo que ya lleva comprado, lo que \
falta, con qué frecuencia lo completa ese campeón en su rol y los cinco campeones enemigos. Después reparte el 100 % \
entre todos.
- **Baseline:** la frecuencia con que ese campeón completa cada objeto en su rol, contando por separado el primero, \
el segundo, el tercero y los demás. Se multiplica por la parte del precio que el jugador ya tiene en componentes.

## Resultado

{_enfrentar("Modelo", evaluacion.general.modelo, "Baseline", evaluacion.general.baseline)}

{_veredicto(evaluacion.general)}

Entre paréntesis, el intervalo al 95 %, con {ENTERO.numero(REMUESTREOS)} remuestreos de partidas completas. Cada \
objeto completado pesa lo mismo, se tarde lo que se tarde en completarlo.

- **Log loss:** penaliza las probabilidades equivocadas. Cuanto más bajo, mejor.
- **Error de calibración (ECE):** diferencia media entre la probabilidad que da al primero y las veces que acierta.
- **Error del oro restante:** diferencia entre el oro que falta para el objeto previsto y el que falta para el real. \
Si acierta, es cero.

## Cuánto aporta la composición rival

El mismo modelo, entrenado con los cinco campeones enemigos y sin ellos:

{_enfrentar("Con ella", evaluacion.general.modelo, "Sin ella", evaluacion.sin_rivales)}

## Con un objeto que no ha visto

Se quitan del entrenamiento los {len(no_vistos.objetos)} objetos más completados, en {TANDAS} tandas, como si los \
estrenara el parche: {", ".join(no_vistos.objetos)}.

Cuando el siguiente es uno de ellos:

{_enfrentar("Modelo", no_vistos.sin_verlos.modelo, "Baseline", no_vistos.sin_verlos.baseline)}

En esos mismos casos, habiéndolos visto:

{_enfrentar("Modelo", no_vistos.habiendolos_visto.modelo, "Baseline", no_vistos.habiendolos_visto.baseline)}

Cuando el siguiente es otro, que es donde se notaría si apostara siempre por lo nuevo:

{_enfrentar("Modelo", no_vistos.resto.modelo, "Baseline", no_vistos.resto.baseline)}

Con el entrenamiento completo, el modelo acierta ahí el \
{PORCENTAJE.medida(no_vistos.resto_habiendolos_visto.modelo.resumen.primero)}.

## Con un parche recién salido

{_enfrentar(f"Con partidas de la {parche}", evaluacion.general.modelo, "Sin ellas", evaluacion.sin_el_parche)}

- **Con partidas de la {parche}:** entrenado con las {ENTERO.numero(anteriores)} de los parches anteriores y las \
{ENTERO.numero(len(bloques.reajuste))} primeras de este.
- **Sin ellas:** solo con las de los parches anteriores, como si este acabara de salir.

## Según el momento

{_desglosar(evaluacion.por_momento)}

- **Al empezar:** el primer minuto después de completar el objeto anterior, o el principio de la partida.
- **Al final:** el último minuto antes de completar el siguiente.

## Por rol

{_desglosar({NOMBRE_DE_ROL[rol]: pareja for rol, pareja in evaluacion.por_rol.items()})}

## Por parche

{_comparar(evaluacion.por_parche)}

Las dos son del modelo. La {anterior} está medida en el bloque de calibración, entrenado con el de ajuste. La \
{parche}, en el de prueba.

## Calibración

{_correccion(evaluacion.calibracion)}

Probabilidad que el modelo da al primero en el bloque de prueba, y veces que acierta. No salen los tramos con menos \
del {PORCENTAJE.numero(TRAMO_MINIMO)} % de los casos:

{_curva(evaluacion.curva)}

## Cómo se ha entrenado

Las partidas se reparten por parche y fecha. Ninguna está en dos bloques, y ningún bloque contiene partidas anteriores \
a las del previo.

{_bloques(bloques)}

De las {ENTERO.numero(recuento.filas)} filas del bloque de prueba, una por jugador y minuto, quedan sin medir:

- **{ENTERO.numero(recuento.sin_siguiente)}** porque la partida acaba antes de que el jugador complete otro objeto.
- **{ENTERO.numero(recuento.ya_lo_tiene)}** porque el siguiente es uno que ya tiene. Lo anulará o lo venderá, y lo \
volverá a comprar.

En el bloque de selección se han elegido estos valores del modelo, por su log loss:

- **Peso del parche actual, {_corto(ajustes.peso)}:** cuánto cuenta cada una de sus partidas por cada una de las \
anteriores. Se elige entre los mayores que {SIN_PESO}, para que el parche actual cuente siempre más.
- **Árboles, {ajustes.arboles}.**

{_pruebas(evaluacion)}

Y estos del baseline:

- **Peso del parche actual:** {_corto(baseline.peso)}.
- **Mezcla con el rol, {_corto(baseline.mezcla)}:** cuántos objetos completados por el campeón pesan tanto como lo \
habitual en su rol. Probados: {_opciones(MEZCLAS)}.
- **Mínimo, {_corto(100 * baseline.minimo)} %:** la parte del precio que se supone en los objetos sin empezar. \
Probados: {_opciones((100 * minimo for minimo in MINIMOS), " %")}.
"""


def _resumenes(pareja: Pareja) -> tuple[Resumen, Resumen]:
    return pareja.modelo.resumen, pareja.baseline.resumen


def _veredicto(general: Pareja) -> str:
    if supera(general):
        return (
            "**El modelo supera al baseline** en log loss y en acierto, y ninguno de los dos intervalos llega a cero."
        )
    return "**El modelo no supera al baseline** en log loss y en acierto a la vez, así que se queda el baseline."


def _enfrentar(nombre: str, uno: Grupo, otro_nombre: str, otro: Grupo) -> str:
    """Una columna para cada uno y otra con la diferencia."""
    return _tabla(
        ["", nombre, otro_nombre, "Diferencia"],
        [
            [metrica, formato.medida(una), formato.medida(otra), formato.diferencia(una - otra)]
            for (metrica, formato), una, otra in zip(METRICAS.items(), uno.resumen, otro.resumen, strict=True)
        ],
    )


def _desglosar(parejas: Mapping[str, Pareja]) -> str:
    """Una fila por grupo, con lo principal de cada uno."""
    filas = []
    for nombre, pareja in parejas.items():
        suyo, otro = _resumenes(pareja)
        filas.append(
            [
                nombre,
                ENTERO.numero(pareja.modelo.compras),
                DECIMAL.medida(suyo.log_loss),
                DECIMAL.diferencia(suyo.log_loss - otro.log_loss),
                PORCENTAJE.medida(suyo.primero),
                PORCENTAJE.diferencia(suyo.primero - otro.primero),
            ]
        )
    return _tabla(
        ["", "Objetos completados", "Log loss", "Frente al baseline", "Acierta el primero", "Frente al baseline"], filas
    )


def _comparar(grupos: Mapping[str, Grupo]) -> str:
    """Una columna por grupo y una fila por métrica."""
    filas = [["Objetos completados", *(ENTERO.numero(grupo.compras) for grupo in grupos.values())]]
    for (metrica, formato), *medidas in zip(METRICAS.items(), *(g.resumen for g in grupos.values()), strict=True):
        filas.append([metrica, *map(formato.medida, medidas)])
    return _tabla(["", *grupos], filas)


def _correccion(calibracion: Calibracion) -> str:
    antes, despues = CUATRO_DECIMALES.numero(calibracion.antes), CUATRO_DECIMALES.numero(calibracion.despues)
    if calibracion.potencia == 1:
        return f"""\
Las probabilidades no se corrigen. En el bloque de calibración, corregir cada mitad con lo que sale de la otra no \
mejora el log loss: es {antes} sin corregir y {despues} al corregir."""
    return f"""\
Las probabilidades se elevan a {_Formato(2).numero(calibracion.potencia)} y se reparten de nuevo para que sumen 100 %. \
En el bloque de calibración, corregir cada mitad con lo que sale de la otra baja el log loss de {antes} a {despues}."""


def _curva(curva: Iterable[Tramo]) -> str:
    return _tabla(
        ["Probabilidad", "Casos", "Media", "Acierto"],
        [
            [
                f"Del {100 * tramo.desde:.0f} al {100 * tramo.hasta:.0f} %",
                f"{PORCENTAJE.numero(tramo.parte)} %",
                f"{PORCENTAJE.numero(tramo.confianza)} %",
                PORCENTAJE.medida(tramo.acierto),
            ]
            for tramo in curva
        ],
    )


def _bloques(bloques: Bloques) -> str:
    filas = []
    for (nombre, uso), bloque in zip(USOS.items(), bloques, strict=True):
        parches = dict.fromkeys(inicio.parche for inicio in bloque)
        desde, hasta = (f"{extremo.fecha.astimezone(UTC):%Y-%m-%d %H:%M}" for extremo in (min(bloque), max(bloque)))
        filas.append([nombre, ", ".join(parches), ENTERO.numero(len(bloque)), desde, hasta, uso])
    return _tabla(
        ["Bloque", "Parches", "Partidas", "Inicio de la primera (UTC)", "Inicio de la última (UTC)", "Para qué"], filas
    )


def _pruebas(evaluacion: Evaluacion) -> str:
    """El log loss de cada peso con cada número de árboles."""
    notas = {SIN_PESO: ", solo como referencia", evaluacion.ajustes.peso: ", el elegido"}
    pesos = dict.fromkeys(ajustes.peso for ajustes in evaluacion.pruebas)
    return _tabla(
        ["Peso", *(f"{arboles} árboles" for arboles in ARBOLES)],
        [
            [
                f"{_corto(peso)}{notas.get(peso, '')}",
                *(CUATRO_DECIMALES.numero(evaluacion.pruebas[Ajustes(peso, arboles)]) for arboles in ARBOLES),
            ]
            for peso in pesos
        ],
    )


def _tabla(cabecera: Sequence[str], filas: Iterable[Sequence[str]]) -> str:
    return "\n".join(f"| {' | '.join(fila)} |" for fila in (cabecera, ["---"] * len(cabecera), *filas))


def _corto(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


def _opciones(valores: Iterable[float], unidad: str = "") -> str:
    *resto, ultimo = (f"{_corto(valor)}{unidad}" for valor in valores)
    return f"{', '.join(resto)} y {ultimo}"
