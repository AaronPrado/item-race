#!/usr/bin/env python3
"""Comprueba qué datos de LoL ofrece GRID Open Access.

Uso: python3 scripts/comprobar_datos_grid.py

Hace unas 10 peticiones y tarda menos de un minuto. En pantalla solo salen nombres de campos y
recuentos, nunca valores: los términos de GRID (cláusula 8.2) limitan qué servicios de IA pueden
procesar sus datos. Las respuestas y los valores de ejemplo quedan en data/raw/muestra_grid/, fuera de git.
"""

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "data" / "raw" / "muestra_grid"
CENTRAL = "https://api-op.grid.gg/central-data/graphql"
ESTADO = "https://api-op.grid.gg/live-data-feed/series-state/graphql"
DDRAGON = "https://ddragon.leagueoflegends.com"
TITULO_LOL = "3"
ESPERA_SNAPSHOT = 11  # segundos; el límite es de 6 peticiones por minuto y serie

# Objetos que delatan el rol. Los de misión son la recompensa por completarla: al principio no están.
ROLES = {"top", "jungle", "mid", "bot", "support"}
MISION = re.compile(r"(top|jungle|mid|bot|support)(?: lane)? quest")
OBJETO_DE_ROL = dict.fromkeys(
    ["scorchclaw pup", "gustwalker hatchling", "mosstomper seedling"], "jungle"
) | dict.fromkeys(
    [
        "world atlas",
        "runic compass",
        "bounty of worlds",
        "bloodsong",
        "celestial opposition",
        "dream maker",
        "solstice sleigh",
        "zaz'zak's realmspike",
    ],
    "support",
)

TODO = object()  # pide el campo entero: si es un objeto, todos sus campos simples
JUGADOR = dict.fromkeys(
    [
        "id",
        "name",
        "roles",
        "money",
        "netWorth",
        "loadoutValue",
        "totalMoneyEarned",
        "inventory",
        "position",
        "level",
        "experiencePoints",
        "alive",
    ],
    TODO,
) | {"character": {"id": TODO, "name": TODO}}
PARTIDA = dict.fromkeys(
    ["id", "sequenceNumber", "started", "startedAt", "finished", "paused", "duration", "clock", "titleVersion"], TODO
) | {"teams": {"id": TODO, "name": TODO, "side": TODO, "players": JUGADOR}}
SERIE = dict.fromkeys(["id", "valid", "updatedAt", "started", "startedAt", "finished"], TODO) | {"games": PARTIDA}

JUG, PAR, SER = "games.teams.players", "games", ""
DATOS = [
    ("Inventario", JUG, "inventory.items"),
    ("Dinero disponible", JUG, "money"),
    ("Net worth", JUG, "netWorth"),
    ("Oro total ganado", JUG, "totalMoneyEarned"),
    ("Campeón", JUG, "character.name"),
    ("Rol", JUG, "roles"),
    ("Posición en el mapa", JUG, "position.x"),
    ("Reloj", PAR, "clock.currentSeconds"),
    ("Duración", PAR, "duration"),
    ("Parche", PAR, "titleVersion.name"),
    ("Hora del snapshot", SER, "updatedAt"),
]

INTROSPECCION = """{ __schema { queryType { name } types { name kind possibleTypes { name }
  fields(includeDeprecated: true) { name args { defaultValue type { kind } } type { ...T } } } } }
fragment T on __Type { kind name ofType { kind name ofType { kind name ofType { kind name ofType { kind name } } } } }"""


class ErrorApi(Exception):
    def __init__(self, mensaje, errores=()):
        super().__init__(mensaje)
        self.errores = list(errores)


class SinRedireccion(urllib.request.HTTPRedirectHandler):
    """Una redirección reenviaría la key a otro servidor."""

    def redirect_request(self, *args, **kwargs):
        return None


class Api:
    def __init__(self, clave):
        self._clave = clave
        self._usos = defaultdict(deque)
        self._abrir = urllib.request.build_opener(SinRedireccion).open
        self.total = 0
        self.avisos = set()

    def _respetar_limite(self, cubo, maximo):
        usos = self._usos[cubo]
        while usos and time.monotonic() - usos[0] > 60:
            usos.popleft()
        if len(usos) >= maximo:
            time.sleep(max(0.0, 60 - (time.monotonic() - usos[0])) + 0.5)
            usos.popleft()
        usos.append(time.monotonic())

    def pedir(self, url, consulta, variables=None, series=()):
        if url == CENTRAL:
            self._respetar_limite("central", 20)
        else:
            self._respetar_limite("estado", 180)
            for serie in series:
                self._respetar_limite(f"serie {serie}", 6)
        peticion = urllib.request.Request(
            url,
            data=json.dumps({"query": consulta, "variables": variables or {}}).encode(),
            headers={"x-api-key": self._clave, "Content-Type": "application/json", "User-Agent": "item-race"},
        )
        self.total += 1
        try:
            with self._abrir(peticion, timeout=30) as respuesta:
                cuerpo = json.load(respuesta)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise ErrorApi(f"acceso denegado (HTTP {e.code}): revisa GRID_API_KEY y su caducidad") from None
            raise ErrorApi(f"HTTP {e.code} en {url}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise ErrorApi(f"sin conexión con {url}: {getattr(e, 'reason', e)}") from None
        except ValueError:
            raise ErrorApi(f"{url} no ha devuelto JSON") from None
        datos, errores = cuerpo.get("data"), cuerpo.get("errors") or []
        mensajes = {str(e.get("message", "error sin mensaje"))[:200] for e in errores}
        if not datos or all(v is None for v in datos.values()):
            raise ErrorApi("; ".join(sorted(mensajes)) or "respuesta vacía", errores)
        self.avisos |= mensajes
        return datos


class Esquema:
    """Construye la consulta solo con los campos que existen, incluidos los tipos propios de LoL."""

    def __init__(self, datos):
        self.tipos = {t["name"]: t for t in datos["__schema"]["types"]}
        self.raiz = self._campos(datos["__schema"]["queryType"]["name"], con_argumentos=True)["seriesState"]
        self.rutas = set()
        self.excluidas = set()

    @staticmethod
    def _base(tipo):
        while tipo.get("ofType"):
            tipo = tipo["ofType"]
        return tipo["name"]

    def _campos(self, tipo, con_argumentos=False):
        """Campos de un tipo; por defecto omite los que exigen argumentos."""
        return {
            c["name"]: self._base(c["type"])
            for c in self.tipos[tipo].get("fields") or []
            if con_argumentos
            or not any(a["type"]["kind"] == "NON_NULL" and a.get("defaultValue") is None for a in c["args"])
        }

    def tipos_lol(self):
        return {n: list(self._campos(n)) for n, t in self.tipos.items() if "lol" in n.lower() and t.get("fields")}

    def campos_con_historial(self):
        patron = re.compile(r"histor|timeline|snapshot|event", re.IGNORECASE)
        return sorted(
            f"{n}.{c}" for n in self.tipos if not n.startswith("__") for c in self._campos(n) if patron.search(c)
        )

    def _partes(self, campos, deseado, ruta, nivel):
        partes = []
        for campo, tipo in campos.items():
            sub = TODO if deseado is TODO else deseado.get(campo)
            aqui = f"{ruta}.{campo}" if ruta else campo
            if sub is None or aqui in self.excluidas:
                continue
            if self.tipos[tipo]["kind"] in ("SCALAR", "ENUM"):
                partes.append(campo)
                self.rutas.add(aqui)
            elif nivel > 0:
                interior = self.seleccion(tipo, sub, aqui, nivel - 1 if sub is TODO else nivel)
                if interior:
                    partes.append(f"{campo} {{ {interior} }}")
        return partes

    def seleccion(self, tipo, deseado, ruta="", nivel=3):
        comunes = self._campos(tipo)
        partes = self._partes(comunes, deseado, ruta, nivel)
        for posible in self.tipos[tipo].get("possibleTypes") or []:
            if "lol" in posible["name"].lower():
                propios = {c: t for c, t in self._campos(posible["name"]).items() if c not in comunes}
                extra = self._partes(propios, deseado, ruta, nivel)
                if extra:
                    partes.append(f"... on {posible['name']} {{ {' '.join(extra)} }}")
        return " ".join(partes)

    def consulta_estado(self, serie, excluidas):
        self.excluidas = excluidas
        return f"{{ seriesState(id: {json.dumps(serie)}) {{ {self.seleccion(self.raiz, SERIE)} }} }}"

    def tiene(self, prefijo, ruta):
        completa = f"{prefijo}.{ruta}" if prefijo else ruta
        return any(r == completa or r.startswith(completa + ".") for r in self.rutas)


def leer_clave():
    for linea in (RAIZ / ".env").read_text(encoding="utf-8").splitlines():
        nombre, _, valor = linea.partition("=")
        if nombre.strip() == "GRID_API_KEY":
            return valor.strip().strip("\"'")
    return ""


def ignorada_por_git(ruta):
    return subprocess.run(["git", "check-ignore", "-q", str(ruta)], cwd=RAIZ, check=False).returncode == 0


def guardar(nombre, contenido):
    texto = contenido if isinstance(contenido, str) else json.dumps(contenido, ensure_ascii=False, indent=1)
    (SALIDA / nombre).write_text(texto, encoding="utf-8")


def buscar_series(api):
    ahora = datetime.now(UTC)

    def tramo(tipo, desde, hasta):
        limites = {k: (ahora + d).isoformat(timespec="seconds") for k, d in (("gte", desde), ("lte", hasta))}
        return {"titleId": TITULO_LOL, "types": [tipo], "startTimeScheduled": limites}

    pagina = "{ edges { node { id startTimeScheduled tournament { id name } } } }"
    # ESPORTS son partidos reales; LOOPFEED, repeticiones en bucle para hacer pruebas.
    datos = api.pedir(
        CENTRAL,
        f"""query($pasadas: SeriesFilter, $ahora: SeriesFilter, $bucle: SeriesFilter, $proximas: SeriesFilter) {{
          pasadas: allSeries(first: 50, filter: $pasadas, orderBy: StartTimeScheduled, orderDirection: DESC) {pagina}
          ahora: allSeries(first: 10, filter: $ahora, orderBy: StartTimeScheduled, orderDirection: DESC) {pagina}
          bucle: allSeries(first: 10, filter: $bucle, orderBy: StartTimeScheduled, orderDirection: DESC) {pagina}
          proximas: allSeries(first: 5, filter: $proximas, orderBy: StartTimeScheduled, orderDirection: ASC) {pagina}
        }}""",
        {
            "pasadas": tramo("ESPORTS", -timedelta(days=120), -timedelta(hours=6)),
            "ahora": tramo("ESPORTS", -timedelta(hours=6), timedelta(0)),
            "bucle": tramo("LOOPFEED", -timedelta(hours=6), timedelta(0)),
            "proximas": tramo("ESPORTS", timedelta(0), timedelta(days=60)),
        },
    )
    guardar("series.json", datos)
    return {k: [e["node"] for e in (v or {}).get("edges", [])] for k, v in datos.items()}


def pedir_estado(api, esquema, serie):
    """Pide una serie; si la API rechaza campos que esa serie no tiene, repite sin ellos."""
    excluidas = set()
    for _ in range(3):
        try:
            return api.pedir(ESTADO, esquema.consulta_estado(serie, excluidas), series=[serie])["seriesState"]
        except ErrorApi as e:
            rutas = {".".join(p for p in (x.get("path") or [])[1:] if isinstance(p, str)) for x in e.errores} - {""}
            if rutas <= excluidas:
                raise
            excluidas |= rutas
    raise ErrorApi("la API sigue rechazando campos tras tres intentos")


def en_curso(api, *grupos):
    """Primera serie empezada y sin terminar de cada grupo, o None."""
    ids = [s["id"] for grupo in grupos for s in grupo]
    vivas = set()
    if ids:
        alias = " ".join(f"s{i}: seriesState(id: {json.dumps(s)}) {{ started finished }}" for i, s in enumerate(ids))
        try:
            datos = api.pedir(ESTADO, f"{{ {alias} }}", series=ids)
            vivas = {ids[int(k[1:])] for k, v in datos.items() if v and v.get("started") and not v.get("finished")}
        except ErrorApi as e:
            api.avisos.add(f"series en curso sin datos: {e}")
    return [next((s["id"] for s in grupo if s["id"] in vivas), None) for grupo in grupos]


def series_terminadas(api, esquema, pasadas):
    """Dos series terminadas de torneos distintos, con seis intentos como máximo."""
    elegidas, torneos, intentos = [], set(), 0
    for serie in pasadas:
        torneo = (serie.get("tournament") or {}).get("id")
        if torneo in torneos or len(elegidas) == 2 or intentos == 6:
            continue
        intentos += 1
        try:
            estado = pedir_estado(api, esquema, serie["id"])
        except ErrorApi as e:
            api.avisos.add(f"serie terminada sin datos: {e}")
            continue
        if estado.get("finished") and estado.get("games"):
            elegidas.append(estado)
            torneos.add(torneo)
    return elegidas


def entidades(estado, prefijo):
    """Serie, partidas empezadas o jugadores a los que pertenece un dato."""
    nivel = [estado]
    for paso in filter(None, prefijo.split(".")):
        nivel = [hijo for padre in nivel for hijo in padre.get(paso) or []]
        if paso == "games":
            nivel = [g for g in nivel if g.get("started") is not False]
    return nivel


def valor(objeto, ruta):
    for paso in ruta.split("."):
        objeto = objeto.get(paso) if isinstance(objeto, dict) else None
    return objeto


def con_dato(estado, prefijo, ruta):
    valores = [valor(e, ruta) for e in entidades(estado, prefijo)]
    return [v for v in valores if v not in (None, "", [], {})], len(valores)


def huella(estado, prefijo, ruta):
    return json.dumps([valor(e, ruta) for e in entidades(estado, prefijo)], sort_keys=True)


def roles_por_objetos(equipo):
    """Rol de cada jugador según su inventario; si solo falta uno, sale por descarte."""
    roles = []
    for jugador in equipo.get("players") or []:
        nombres = [i["name"].lower() for i in valor(jugador, "inventory.items") or []]
        mision = next((m[1] for m in map(MISION.search, nombres) if m), None)
        roles.append(mision or next((OBJETO_DE_ROL[n] for n in nombres if n in OBJETO_DE_ROL), None))
    if len(roles) == 5 and roles.count(None) == 1 and len(set(roles)) == 5:
        roles[roles.index(None)] = (ROLES - set(roles)).pop()
    return roles


def comprobar_roles(api, columnas):
    """Cobertura del rol en Central Data y por objetos, y coincidencia entre ambas fuentes."""
    ids = sorted({j["id"] for estado in columnas.values() for j in entidades(estado, JUG)})
    alias = " ".join(f"p{i}: player(id: {json.dumps(j)}) {{ roles {{ name }} }}" for i, j in enumerate(ids))
    datos = {ids[int(k[1:])]: v for k, v in api.pedir(CENTRAL, f"{{ {alias} }}").items()} if ids else {}
    guardar("roles.json", datos)
    central = {j: " ".join(r["name"] for r in (v or {}).get("roles") or []) for j, v in datos.items()}
    print(f"- Central Data: {sum(map(bool, central.values()))}/{len(ids)} jugadores con rol")
    pares, comparados = defaultdict(Counter), set()
    for nombre, estado in columnas.items():
        equipos = [(e.get("players") or [], roles_por_objetos(e)) for e in entidades(estado, "games.teams")]
        asignados = Counter(r for _, roles in equipos for r in roles if r)
        print(
            f"- Por objetos, {nombre.lower()}: {sum(set(r) == ROLES for _, r in equipos)}/{len(equipos)} equipos completos; "
            f"por rol: {', '.join(f'{r} {asignados[r]}' for r in sorted(ROLES))}"
        )
        for jugadores, roles in equipos:
            for jugador, rol in zip(jugadores, roles, strict=True):
                if rol and central.get(jugador["id"]):
                    pares[central[jugador["id"]]][rol] += 1
                    comparados.add(jugador["id"])
    coinciden, total = sum(max(c.values()) for c in pares.values()), sum(sum(c.values()) for c in pares.values())
    unica = len({c.most_common(1)[0][0] for c in pares.values()}) == len(pares)
    print(
        f"- Coinciden las dos fuentes: {coinciden}/{total}, con {len(comparados)} jugadores"
        + ("" if unica else " (varios roles de Central Data caen en el mismo)")
    )


def publico(ruta):
    with urllib.request.urlopen(f"{DDRAGON}/{ruta}", timeout=30) as respuesta:
        return json.load(respuesta)


def comprobar_catalogo(columnas):
    """Objetos y campeones que existen por nombre en Data Dragon, en la versión de cada partida."""
    versiones, vistos = publico("api/versions.json"), defaultdict(set)
    for estado in columnas.values():
        for partida in entidades(estado, "games"):
            parche = str(valor(partida, "titleVersion.name")).split(".")[:2]
            version = next((v for v in versiones if v.split(".")[:2] == parche), None)
            for jugador in entidades(partida, "teams.players"):
                vistos[version, "champion"].add(valor(jugador, "character.name"))
                vistos[version, "item"].update(i["name"] for i in valor(jugador, "inventory.items") or [])
    casan, total = Counter(), Counter()
    for (version, tipo), nombres in vistos.items():
        datos = publico(f"cdn/{version}/data/en_US/{tipo}.json")["data"] if version else {}
        total[tipo] += len(nombres)
        casan[tipo] += len(nombres & {d["name"] for d in datos.values()})
    sin_version = "" if all(v for v, _ in vistos) else ". Hay parches que no están en Data Dragon"
    print(
        f"- Casan por nombre: objetos {casan['item']}/{total['item']}, campeones {casan['champion']}/{total['champion']}{sin_version}"
    )


def tabla(filas):
    return "\n".join(
        "| " + " | ".join(str(c) for c in f) + " |" for f in [filas[0], ["---"] * len(filas[0]), *filas[1:]]
    )


def ejecutar(api):
    datos = api.pedir(ESTADO, INTROSPECCION)
    guardar("esquema_series_state.json", datos)
    esquema = Esquema(datos)

    print("## Esquema de Series State\n\nTipos propios de LoL:")
    for nombre, campos in sorted(esquema.tipos_lol().items()) or [("ninguno", [])]:
        print(f"- {nombre}: {', '.join(campos)}")
    print("Campos con nombre de historial:", ", ".join(esquema.campos_con_historial()[:10]) or "ninguno")

    series = buscar_series(api)
    directo, bucle = en_curso(api, series["ahora"], series["bucle"])
    vivas = {k: s for k, s in (("En directo", directo), ("Prueba en bucle", bucle)) if s}
    columnas = {nombre: pedir_estado(api, esquema, serie) for nombre, serie in vivas.items()}
    for i, estado in enumerate(series_terminadas(api, esquema, series["pasadas"]), 1):
        columnas[f"Terminada {i}"] = estado

    print("\n## Cobertura (entidades con dato / total)\n")
    filas = [["Dato", "Campo", "En el esquema", *columnas]]
    evidencias = [["Dato", "Campo", *columnas]]
    for dato, prefijo, ruta in DATOS:
        celdas = [con_dato(e, prefijo, ruta) for e in columnas.values()]
        filas.append(
            [dato, ruta, "sí" if esquema.tiene(prefijo, ruta) else "no", *(f"{len(v)}/{n}" for v, n in celdas)]
        )
        evidencias.append([dato, ruta, *(json.dumps(v[0], ensure_ascii=False)[:160] if v else "—" for v, _ in celdas)])
    print(tabla(filas))

    if vivas:
        print(f"\n## ¿Cambia entre dos consultas separadas {ESPERA_SNAPSHOT} s?\n")
        time.sleep(ESPERA_SNAPSHOT)
        for nombre, serie in vivas.items():
            nuevo = pedir_estado(api, esquema, serie)
            retraso = time.time() - datetime.fromisoformat(nuevo["updatedAt"]).timestamp()
            guardar(f"{nombre.lower().replace(' ', '_')}_2.json", nuevo)
            for dato, prefijo, ruta in DATOS:
                if dato in ("Hora del snapshot", "Reloj", "Dinero disponible", "Inventario"):
                    cambia = huella(columnas[nombre], prefijo, ruta) != huella(nuevo, prefijo, ruta)
                    print(f"- {nombre}, {dato.lower()}: {'cambia' if cambia else 'igual'}")
            print(f"- {nombre}, retraso del snapshot: {retraso:.0f} s")

    print("\n## Rol\n")
    try:
        comprobar_roles(api, columnas)
    except ErrorApi as e:
        print(f"- Sin comprobar: {e}")
    print("\n## Catálogo de Data Dragon\n")
    try:
        comprobar_catalogo(columnas)
    except OSError as e:
        print(f"- Sin comprobar: Data Dragon no responde ({e})")

    print("\n## Sin verificar\n")
    pendientes = [] if directo else ["partido profesional en directo: no hay ninguno ahora (próximos en series.json)"]
    pendientes += [f"serie terminada {i}: no encontrada" for i in (1, 2) if f"Terminada {i}" not in columnas]
    print("\n".join(f"- {p}" for p in pendientes) or "Nada.")
    if api.avisos:
        print("\nAvisos de la API:\n" + "\n".join(f"- {a}" for a in sorted(api.avisos)))

    for nombre, estado in columnas.items():
        guardar(f"{nombre.lower().replace(' ', '_')}.json", estado)
    guardar("evidencias.md", "# Valores de ejemplo (no publicar)\n\n" + tabla(evidencias) + "\n")
    print(f"\n{api.total} peticiones. Valores de ejemplo: {SALIDA / 'evidencias.md'} (no publicar)")


def main():
    clave = leer_clave()
    if not clave:
        print("GRID_API_KEY está vacía en .env. No se ha hecho ninguna petición.")
        return 2
    if not ignorada_por_git(SALIDA / "x"):
        print(f"{SALIDA} no está ignorada por git. No se ha hecho ninguna petición.")
        return 2
    SALIDA.mkdir(parents=True, exist_ok=True)
    try:
        ejecutar(Api(clave))
    except ErrorApi as e:
        print(f"\nERROR: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
