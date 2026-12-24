"""Informe de una evaluación, en Markdown."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC
from pathlib import Path
from typing import NamedTuple

from item_race import tablas
from item_race.bloques import Bloques
from item_race.calibracion import Calibracion
from item_race.config import RAIZ
from item_race.evaluacion import MEZCLAS, MINIMOS, SIN_PESO, Evaluacion, Grupo, evaluar
from item_race.metricas import REMUESTREOS, TRAMO_MINIMO, Medida, Tramo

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
    "Ajuste": "Contar las frecuencias con las que se elige y se calibra",
    "Selección": "Elegir el peso del parche actual, la mezcla con el rol y el mínimo",
    "Calibración": "Corregir las probabilidades",
    "Reajuste": "Contar las frecuencias de la prueba, junto con todas las anteriores",
    "Prueba": "Medir",
}
ROLES = {"TOP": "Top", "JUNGLE": "Jungla", "MIDDLE": "Medio", "BOTTOM": "Tirador", "UTILITY": "Apoyo"}


def generar(
    parche: str, origen: Path = tablas.CARPETA, destino: Path = CARPETA, avisar: Callable[[str], None] = print
) -> None:
    """Evalúa el baseline en un parche y guarda el informe. Con las mismas tablas sale siempre el mismo."""
    evaluacion = evaluar(parche, origen)
    fichero = destino / f"baseline_{evaluacion.parche}.md"
    destino.mkdir(parents=True, exist_ok=True)
    fichero.write_text(redactar(evaluacion), encoding="utf-8")
    for (metrica, formato), medida in zip(METRICAS.items(), evaluacion.con_el_parche.resumen, strict=True):
        avisar(f"{metrica}: {formato.medida(medida)}")
    avisar(f"Informe completo en {fichero}")


def redactar(evaluacion: Evaluacion) -> str:
    parche, bloques, ajustes, recuento = evaluacion.parche, evaluacion.bloques, evaluacion.ajustes, evaluacion.recuento
    anterior = bloques.calibracion[0].parche
    anteriores = len(bloques.ajuste) + len(bloques.seleccion) + len(bloques.calibracion)
    return f"""\
# Baseline del siguiente objeto en el parche {parche}

Cuánto acierta el baseline el siguiente objeto que completará cada campeón. Está medido en \
{ENTERO.numero(len(bloques.prueba))} clasificatorias, con {ENTERO.numero(evaluacion.con_el_parche.compras)} objetos \
completados, todas posteriores a las que se han usado para ajustarlo. No dice cuánto acertaría en partidas profesionales.

**Baseline:** la frecuencia con que ese campeón completa cada objeto en su rol, contando por separado el primero, el \
segundo, el tercero y los demás. Se multiplica por la parte del precio que el jugador ya tiene en componentes.

## Resultado

{_resultado(evaluacion)}

Entre paréntesis, el intervalo al 95 %, con {ENTERO.numero(REMUESTREOS)} remuestreos de partidas completas. Cada \
objeto completado pesa lo mismo, se tarde lo que se tarde en completarlo.

- **Con partidas de la {parche}:** ajustado con las {ENTERO.numero(anteriores)} de los parches anteriores y las \
{ENTERO.numero(len(bloques.reajuste))} primeras de este.
- **Sin ellas:** solo con las de los parches anteriores, como si este acabara de salir.
- **Log loss:** penaliza las probabilidades equivocadas. Cuanto más bajo, mejor.
- **Error de calibración (ECE):** diferencia media entre la probabilidad que da al primero y las veces que acierta.
- **Error del oro restante:** diferencia entre el oro que falta para el objeto previsto y el que falta para el real. \
Si acierta, es cero.

## Según el momento

{_comparar(evaluacion.por_momento)}

- **Al empezar:** el primer minuto después de completar el objeto anterior, o el principio de la partida.
- **Al final:** el último minuto antes de completar el siguiente.

## Por rol

{_comparar({ROLES[rol]: grupo for rol, grupo in evaluacion.por_rol.items()})}

## Por parche

{_comparar(evaluacion.por_parche)}

La {anterior} está medida en el bloque de calibración, con las frecuencias del de ajuste. La {parche}, en el de prueba.

## Calibración

{_correccion(evaluacion.calibracion)}

Probabilidad que da al primero en el bloque de prueba, y veces que acierta. No salen los tramos con menos del \
{PORCENTAJE.numero(TRAMO_MINIMO)} % de los casos:

{_curva(evaluacion.curva)}

## Cómo se ha ajustado

Las partidas se reparten por parche y fecha. Ninguna está en dos bloques, y ningún bloque contiene partidas anteriores \
a las del previo.

{_bloques(bloques)}

De las {ENTERO.numero(recuento.filas)} filas del bloque de prueba, una por jugador y minuto, quedan sin medir:

- **{ENTERO.numero(recuento.sin_siguiente)}** porque la partida acaba antes de que el jugador complete otro objeto.
- **{ENTERO.numero(recuento.ya_lo_tiene)}** porque el siguiente es uno que ya tiene. Lo anulará o lo venderá, y lo \
volverá a comprar.

En el bloque de selección se han elegido estos valores, por su log loss ya calibrado:

- **Peso del parche actual, {_corto(ajustes.peso)}:** cuánto cuenta cada una de sus partidas por cada una de las \
anteriores.
- **Mezcla con el rol, {_corto(ajustes.mezcla)}:** cuántos objetos completados por el campeón pesan tanto como lo \
habitual en su rol. Probados: {_opciones(MEZCLAS)}.
- **Mínimo, {_corto(100 * ajustes.minimo)} %:** la parte del precio que se supone en los objetos sin empezar. \
Probados: {_opciones((100 * minimo for minimo in MINIMOS), " %")}.

El peso se elige entre los mayores que {SIN_PESO}, para que el parche actual cuente siempre más que los anteriores:

{_pesos(evaluacion)}
"""


def _resultado(evaluacion: Evaluacion) -> str:
    con, sin = evaluacion.con_el_parche.resumen, evaluacion.sin_el_parche.resumen
    return _tabla(
        ["", f"Con partidas de la {evaluacion.parche}", "Sin ellas", "Diferencia"],
        [
            [metrica, formato.medida(una), formato.medida(otra), formato.diferencia(una - otra)]
            for (metrica, formato), una, otra in zip(METRICAS.items(), con, sin, strict=True)
        ],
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


def _pesos(evaluacion: Evaluacion) -> str:
    """El log loss de cada peso, con la mezcla y el mínimo que mejor le van."""
    notas = {SIN_PESO: ", solo como referencia", evaluacion.ajustes.peso: ", el elegido"}
    mejores: dict[float, float] = {}
    for ajustes, log_loss in evaluacion.pruebas.items():
        mejores[ajustes.peso] = min(log_loss, mejores.get(ajustes.peso, log_loss))
    return _tabla(
        ["Peso", "Log loss en el bloque de selección"],
        [
            [f"{_corto(peso)}{notas.get(peso, '')}", CUATRO_DECIMALES.numero(log_loss)]
            for peso, log_loss in mejores.items()
        ],
    )


def _tabla(cabecera: Sequence[str], filas: Iterable[Sequence[str]]) -> str:
    return "\n".join(f"| {' | '.join(fila)} |" for fila in (cabecera, ["---"] * len(cabecera), *filas))


def _corto(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


def _opciones(valores: Iterable[float], unidad: str = "") -> str:
    *resto, ultimo = (f"{_corto(valor)}{unidad}" for valor in valores)
    return f"{', '.join(resto)} y {ultimo}"
