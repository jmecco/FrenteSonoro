"""La foto completa de una partida: guardarla y volver a ella en el mismo punto.

Se guarda el estado entero y no la semilla con las entradas: repetir la partida desde el principio para llegar al mismo
sitio tardaría demasiado. ``guardar`` recorre todo lo que cuelga de la simulación (soldados, vehículos, bots, balas en
vuelo, banderas, comandante, tiempo, azar...) y lo convierte en datos simples que caben en un JSON; ``cargar`` hace el
camino contrario. Con las mismas entradas, la partida cargada sigue exactamente igual que habría seguido la original.

Reglas:
- Nada de pickle ni de eval. Solo se crean objetos de las clases de ``_clases()``; cualquier otra cosa es un error, al
  guardar y al cargar. Una clase nueva que forme parte de la partida en esos módulos entra sola; un módulo nuevo se añade
  a ``MODULOS``.
- Lo compartido sigue siendo compartido: cada objeto se guarda una vez y los demás sitios lo citan por su número.
- El mapa no se guarda: se vuelve a generar desde su ficha y encima se ponen los cambios de la partida (cráteres,
  brechas, muros caídos, árboles tumbados, obras, humo).
- Las rutas de los bots (campos de flujo) ocupan mucho y se recalculan, cada una con los costes que tenía: durante la
  partida pueden haber quedado calculadas de antes de una obra, y con otros costes los bots irían por otro sitio.

Aquí no se sabe nada de archivos, ranuras ni menús: eso está en ``juego/interfaz/partidas_guardadas.py``.
"""
from __future__ import annotations

import copy
import importlib
import inspect
import random
from collections import deque

from ..mundo import catalogo
from ..mundo.mapa import Edificio, Mapa, Obstaculo, Plataforma, Zona
from ..mundo.navegacion import Navegacion

FORMATO = 1               # se sube si cambia la forma de la foto
MODULOS = ("simulacion.simulacion", "simulacion.entidades", "simulacion.armas_sim", "simulacion.modos", "simulacion.frente", "simulacion.comandante",
		   "simulacion.logistica", "simulacion.destruccion", "simulacion.clima", "simulacion.operaciones", "ia.bots", "ia.doctrina", "ia.adaptativa")
NO_SE_GUARDA = ("_datos",)     # copias de las tablas de datos que cada objeto vuelve a buscar solo
DEL_MAPA = {"O": (Obstaculo, "obstaculos"), "P": (Plataforma, "plataformas"), "Z": (Zona, "zonas"), "E": (Edificio, "edificios")}


class FotoNoValida(ValueError):
	"""La partida tiene algo que no se sabe guardar, o la foto no se puede leer."""


_CLASES: dict = {}


def _clases() -> dict:
	"""nombre -> clase de todo lo que puede formar parte de una partida guardada."""
	if not _CLASES:
		raiz = __name__.split(".")[0]
		for m in MODULOS:
			modulo = importlib.import_module(f"{raiz}.{m}")
			for nombre, c in vars(modulo).items():
				if inspect.isclass(c) and c.__module__ == modulo.__name__:
					_CLASES[f"{m}.{nombre}"] = c
		_CLASES["mundo.mapa.Obstaculo"] = Obstaculo             # los sacos y muros que se construyen durante la partida
	return _CLASES


def _campos(o) -> dict:
	d = dict(getattr(o, "__dict__", {}))
	for c in type(o).__mro__:
		ranuras = c.__dict__.get("__slots__", ())
		for k in (ranuras,) if isinstance(ranuras, str) else ranuras:
			if hasattr(o, k):
				d[k] = getattr(o, k)
	return {k: v for k, v in d.items() if k not in NO_SE_GUARDA}


# ====================================================================== guardar
class _Codificador:
	"""Convierte un grafo de objetos en una lista de datos simples. Los números, textos y None van tal cual; el resto es una
	lista que empieza por una letra: «t» una tupla, «r» la cita de un objeto de la lista, «M» el mapa, «N» la navegación y
	«O», «P», «Z» y «E» una pieza original del mapa por su posición."""

	def __init__(self, mapa: Mapa, nav: Navegacion):
		self.mapa, self.nav = mapa, nav
		self.nombres = {c: n for n, c in _clases().items()}
		self.numeros: dict[int, int] = {}
		self.objetos: list = []
		self._vivos: list = []             # para que nadie reutilice un id() mientras se guarda
		self.piezas = {}
		for letra, (_, lista) in DEL_MAPA.items():
			originales = (mapa._original or {}).get("obstaculos", mapa.obstaculos) if letra == "O" else getattr(mapa, lista)
			for i, p in enumerate(originales):
				self.piezas[id(p)] = [letra, i]

	def valor(self, o):
		"""El dato simple de un valor. Los objetos se apuntan en la lista y se rellenan después (sin recursión sin fin)."""
		if o is None or type(o) in (bool, int, float, str):
			return o
		if type(o) is tuple:
			return ["t"] + [self.valor(x) for x in o]
		if o is self.mapa:
			return ["M"]
		if o is self.nav:
			return ["N"]
		if id(o) in self.piezas:
			return self.piezas[id(o)]
		if id(o) in self.numeros:
			return ["r", self.numeros[id(o)]]
		n = self.numeros[id(o)] = len(self.objetos)
		self._vivos.append(o)
		self.objetos.append(None)
		self.objetos[n] = self._objeto(o)
		return ["r", n]

	def _objeto(self, o) -> list:
		tipo = type(o)
		if tipo is dict:
			return ["d", [[self.valor(k), self.valor(v)] for k, v in o.items()]]
		if tipo is list:
			return ["l", [self.valor(x) for x in o]]
		if tipo is set:
			return ["s", [self.valor(x) for x in o]]
		if tipo is deque:
			return ["c", o.maxlen, [self.valor(x) for x in o]]
		if tipo is random.Random:
			version, numeros, gauss = o.getstate()
			return ["a", version, list(numeros), gauss]
		nombre = self.nombres.get(tipo)
		if nombre is None:
			raise FotoNoValida(f"No se sabe guardar {tipo.__module__}.{tipo.__name__}")
		return ["o", nombre, [[k, self.valor(v)] for k, v in _campos(o).items()]]


def _nav_de_serie(mapa: Mapa) -> Navegacion:
	"""La navegación del mapa como estaba antes de la partida (en una copia ligera: el mapa en juego no se toca)."""
	m = copy.copy(mapa)
	m.crateres, m._rejilla_cr = [], {}
	if mapa._original is not None:
		m.obstaculos = mapa._original["obstaculos"]
	return Navegacion(m)


def _loc_costes(loc: str) -> str:
	return "agua_profunda" if loc == "submarino" else loc


def _diferencias(base: list, lista: list) -> list:
	return [[i, v] for i, (b, v) in enumerate(zip(base, lista, strict=True)) if b != v]


def _guardar_nav(nav: Navegacion) -> dict:
	"""Los costes, como diferencias con los del mapa de serie, y las claves de los campos de flujo en su orden."""
	serie = getattr(nav, "_de_serie", None)
	if serie is None:                                        # se hace una vez por partida: en un mapa gigante tarda
		serie = nav._de_serie = _nav_de_serie(nav.mapa)
	listas: list = []
	numeros: dict[int, int] = {}

	def numero(loc: str, costes: list) -> int:
		if id(costes) not in numeros:
			numeros[id(costes)] = len(listas)
			listas.append([_loc_costes(loc), _diferencias(serie._coste_celda(loc), costes)])
		return numeros[id(costes)]

	costes = {loc: numero(loc, c) for loc, c in nav._costes.items()}
	con = getattr(nav, "_costes_campo", {})
	campos = [[loc, list(celda) if celda else None, numero(loc, con[(loc, celda)])] for loc, celda in getattr(nav, "_campos", {})]
	pendientes = getattr(nav, "_pendientes", None)
	if pendientes is not None:
		serie._coste_celda("pie")
		pendientes = _diferencias(serie._pendientes, pendientes)
	return {"listas": listas, "costes": costes, "campos": campos, "pendientes": pendientes}


def guardar(sim, ficha: dict, extra=None) -> dict:
	"""La foto de una partida entre dos pasos. ``ficha`` es la del mapa que se juega; ``extra``, lo que quiera añadir quien
	guarda (datos simples, diccionarios, listas, conjuntos y objetos de la simulación)."""
	mapa = sim.mapa
	cod = _Codificador(mapa, sim.nav)
	originales = (mapa._original or {}).get("obstaculos", mapa.obstaculos)
	quedan = {id(o) for o in mapa.obstaculos}
	foto = {
		"formato": FORMATO, "ficha": ficha, "sim": cod.valor(sim), "extra": cod.valor(extra),
		"mapa": {
			# Los obstáculos de serie que ya no están y los que se han añadido: un mapa tiene miles y cambian pocos.
			"quitados": [i for i, o in enumerate(originales) if id(o) not in quedan],
			"puestos": [cod.valor(o) for o in mapa.obstaculos if id(o) not in cod.piezas],
			"brechas": [[i, cod.valor(e.puertas), cod.valor(e.brechas)] for i, e in enumerate(mapa.edificios) if e.brechas],
			"destructibles": cod.valor(mapa.destructibles), "humos": cod.valor(mapa.humos), "t_humo": mapa.t_humo,
			"crateres": cod.valor(mapa.crateres),
		},
		"nav": _guardar_nav(sim.nav),
	}
	foto["objetos"] = cod.objetos
	return foto


# ====================================================================== cargar
class _Decodificador:
	def __init__(self, mapa: Mapa, nav: Navegacion, objetos: list):
		self.mapa, self.nav = mapa, nav
		self.piezas = {letra: list(getattr(mapa, lista)) for letra, (_, lista) in DEL_MAPA.items()}
		clases = _clases()
		vacios = {"d": dict, "l": list, "s": set, "a": random.Random}
		self.objetos = []
		for o in objetos:                                    # primero todos vacíos: así se pueden citar unos a otros
			if o[0] == "o":
				if o[1] not in clases:
					raise FotoNoValida(f"Clase desconocida: {o[1]}")
				self.objetos.append(clases[o[1]].__new__(clases[o[1]]))
			else:
				self.objetos.append(deque(maxlen=o[1]) if o[0] == "c" else vacios[o[0]]())
		for o, dato in zip(self.objetos, objetos, strict=True):
			self._rellenar(o, dato)

	def valor(self, v):
		if not isinstance(v, list):
			return v
		letra = v[0]
		if letra == "r":
			return self.objetos[v[1]]
		if letra == "t":
			return tuple(self.valor(x) for x in v[1:])
		if letra == "M":
			return self.mapa
		if letra == "N":
			return self.nav
		return self.piezas[letra][v[1]]

	def _rellenar(self, o, dato: list) -> None:
		letra = dato[0]
		if letra == "d":
			for k, v in dato[1]:
				o[self.valor(k)] = self.valor(v)
		elif letra == "l":
			o.extend(self.valor(x) for x in dato[1])
		elif letra == "s":
			o.update(self.valor(x) for x in dato[1])
		elif letra == "c":
			o.extend(self.valor(x) for x in dato[2])
		elif letra == "a":
			o.setstate((dato[1], tuple(dato[2]), dato[3]))
		else:
			for k, v in dato[2]:
				setattr(o, k, self.valor(v))


def _cargar_nav(nav: Navegacion, d: dict) -> None:
	"""Con el mapa todavía como de serie: rehace los costes que había y, con ellos, los campos de flujo."""
	listas = []
	for loc, dif in d["listas"]:
		costes = list(nav._coste_celda(loc))
		for i, v in dif:
			costes[i] = v
		listas.append(costes)
	if d["pendientes"] is not None:
		nav._coste_celda("pie")
		for i, v in d["pendientes"]:
			nav._pendientes[i] = v
	nav._costes = {loc: listas[n] for loc, n in d["costes"].items()}
	nav._campos, nav._costes_campo = {}, {}
	for loc, celda, n in d["campos"]:
		clave = (loc, tuple(celda) if celda else None)
		nav._campos[clave] = nav.calcular_campo(clave[1], listas[n])
		nav._costes_campo[clave] = listas[n]


def cargar(foto: dict) -> tuple:
	"""(simulación, extra) de una foto. Lanza FotoNoValida si no se puede leer."""
	if not isinstance(foto, dict) or foto.get("formato") != FORMATO:
		raise FotoNoValida("La partida guardada tiene otro formato")
	mapa = catalogo.construir(foto["ficha"])
	mapa.guardar_original()                                  # si otra partida usó este mapa, vuelve a estar como de serie
	try:
		nav = Navegacion(mapa)
		_cargar_nav(nav, foto["nav"])
		dec = _Decodificador(mapa, nav, foto["objetos"])
		d = foto["mapa"]
		quitados = set(d["quitados"])
		mapa.obstaculos = [o for i, o in enumerate(mapa.obstaculos) if i not in quitados] + [dec.valor(o) for o in d["puestos"]]
		for i, puertas, brechas in d["brechas"]:
			mapa.edificios[i].puertas, mapa.edificios[i].brechas = dec.valor(puertas), dec.valor(brechas)
		mapa.destructibles, mapa.humos, mapa.t_humo = dec.valor(d["destructibles"]), dec.valor(d["humos"]), d["t_humo"]
		mapa.crateres = dec.valor(d["crateres"])
		mapa._indexar_crateres()
		mapa.indexar()
		return dec.valor(foto["sim"]), dec.valor(foto["extra"])
	except (KeyError, IndexError, TypeError, AttributeError) as e:
		raise FotoNoValida(f"La partida guardada está incompleta: {e!r}") from e
