"""Guardar la partida y volver a ella: las diez ranuras, sus menús y lo que se recuerda además de la simulación.

- Cada ranura es un archivo, data/partidas/ranura_<n>, con una cabecera (qué batalla es y cuándo se guardó, para el
  menú) y la foto de la partida (``juego/simulacion/guardado.py``).
- La primera vez que se guarda una partida se elige la ranura; desde entonces, y también si se cargó de una, «Guardar
  partida» escribe en esa sin preguntar. Cargar una partida no borra su ranura.
- Además de la simulación se guarda lo que sabe la pantalla de la partida: la baliza, los avisos ya dichos, el asistente
  de vuelo, la cuenta de estadísticas... Los sonidos en marcha no: se rehacen solos con el estado de la partida.
- Una partida solo se puede seguir con lo mismo con que se guardó: la versión del juego, la del generador de mapas y los
  mods activos. Si algo cambió se dice qué y no se carga, pero la ranura no se toca.
- Qué partidas se pueden guardar lo dice ``ORIGENES``, según desde dónde se empezó (``iniciar_local(origen=...)``). Para
  sumar otra modalidad basta con darle un origen y comprobar que su modo y su ``info`` son datos que caben en la foto.
"""
from __future__ import annotations

import datetime
import time
from collections import deque

import pygame

from .. import VERSION
from ..mundo import generador
from ..nucleo import cifrado, mods, registro, rutas
from ..nucleo.i18n import es, tr
from ..simulacion import guardado
from . import ayudas, partida
from .menus import Menu, Opcion, confirmar

log = registro.log("partidas")
RANURAS = 10
ORIGENES = {"rapida": es("partida rápida"), "historica": es("batalla histórica")}
MESES = (es("enero"), es("febrero"), es("marzo"), es("abril"), es("mayo"), es("junio"), es("julio"), es("agosto"), es("septiembre"), es("octubre"),
		 es("noviembre"), es("diciembre"))
VACIA, DANADA, BUENA = "vacia", "dañada", "buena"

# Lo que no se recuerda de cada parte de la pantalla: relojes del ordenador, sonidos en marcha y qué menús hay abiertos.
NO_RECORDAR = {
	"juego": {"info", "t_inicio", "ultima_entrada_t", "_radio_pendiente", "tonos_vuelo", "pausada", "_pausa_evento", "aparicion_abierta", "fin_mostrado",
			  "_saliendo", "_mov_previo"},
	"guia": {"iniciada", "terminada"},             # el registro para probadores anota también el comienzo de esta sesión
	"frente": {"cajas", "abrir_menu"},             # las cajas van aparte: citan a la baliza
}


# ====================================================================== las ranuras
def _ruta(n: int):
	return rutas.partidas() / f"ranura_{n:02d}.json"


_cabeceras: dict = {}              # ranura -> (fecha y tamaño del archivo, estado, cabecera): los menús la piden en cada tecla


def leer_cabecera(n: int) -> tuple[str, dict]:
	"""(VACIA, DANADA o BUENA, cabecera) de una ranura."""
	r = cifrado.ruta(_ruta(n))
	try:
		st = r.stat()
	except OSError:
		return VACIA, {}
	clave = (str(r), st.st_mtime_ns, st.st_size)
	if _cabeceras.get(n, (None,))[0] != clave:
		try:
			cab = cifrado.leer_json(r)["cabecera"]
			datetime.datetime.fromisoformat(cab["fecha"])
			_cabeceras[n] = (clave, BUENA, cab)
		except Exception:
			log.warning("Ranura %s ilegible", n, exc_info=True)
			_cabeceras[n] = (clave, DANADA, {})
	return _cabeceras[n][1:]


def _fecha(iso: str) -> str:
	f = datetime.datetime.fromisoformat(iso)
	return tr("{d} de {mes} de {a} a las {h}").format(d=f.day, mes=tr(MESES[f.month - 1]), a=f.year, h=f.strftime("%H:%M"))


def texto_ranura(n: int) -> str:
	estado, cab = leer_cabecera(n)
	if estado == VACIA:
		return tr("Ranura {n}, vacía").format(n=n)
	if estado == DANADA:
		return tr("Ranura {n}, dañada: no se puede leer").format(n=n)
	return tr("Ranura {n}, {tipo}, {mapa}, guardada por última vez el {f}").format(
		n=n, tipo=tr(ORIGENES.get(cab.get("origen"), "")), mapa=cab.get("mapa", ""), f=_fecha(cab["fecha"]))


def detalle_ranura(n: int) -> str:
	"""Lo que dice F1 en una ranura ocupada: cómo iba la batalla."""
	estado, cab = leer_cabecera(n)
	if estado != BUENA:
		return ""
	marcador = ", ".join(tr("{e}, {t} tickets").format(e=e, t=t) for e, t in cab.get("tickets", []))
	return tr("{modo}. Llevas {m} minutos de batalla. {t}. Guardada con la versión {v} del juego.").format(
		modo=cab.get("modo", ""), m=int(cab.get("minutos", 0)), t=marcador, v=cab.get("version", ""))


def _condiciones() -> dict:
	"""Lo que tiene que ser igual al guardar y al cargar."""
	return {"version": VERSION, "generador": generador.VERSION_GENERADOR, "mods": [[m["id"], str(m.get("version", ""))] for m in mods.activos()]}


def por_que_no(cab: dict) -> str:
	"""Por qué no se puede seguir esta partida con el juego de ahora, o "" si se puede."""
	ahora = _condiciones()
	if cab.get("version") != ahora["version"] or cab.get("generador") != ahora["generador"]:
		return tr("Esta partida se guardó con la versión {v} del juego y no se puede seguir con la {a}. La ranura no se ha tocado.").format(
			v=cab.get("version", ""), a=VERSION)
	if cab.get("mods") != ahora["mods"]:
		nombres = ", ".join(m[0] for m in cab.get("mods") or []) or tr("ninguno")
		return tr("Esta partida se guardó con otros mods activos: {m}. Actívalos igual, reinicia el juego y vuelve a cargarla.").format(m=nombres)
	return ""


# ====================================================================== lo que recuerda la pantalla de la partida
def _es_dato(v) -> bool:
	if v is None or type(v) in (bool, int, float, str):
		return True
	if type(v) is dict:
		return all(_es_dato(k) and _es_dato(x) for k, x in v.items())
	return type(v) in (list, tuple, set, deque) and all(_es_dato(x) for x in v)


def _partes(juego) -> dict:
	return {"juego": juego, "guia": juego.guia, "frente": juego.frente, "orient": juego.orient, "contador": juego.red.contador}


def _recordar(juego) -> dict:
	partes = {nombre: {k: v for k, v in vars(o).items() if k not in NO_RECORDAR.get(nombre, ()) and _es_dato(v)}
			  for nombre, o in _partes(juego).items() if o is not None}
	b = juego.baliza
	baliza = None if b is None else {k: v for k, v in vars(b).items() if _es_dato(v)}
	# Una caja de suministros suena mientras la baliza de ahora lleva a ella: basta con saber si es esa.
	cajas = [dict(c, baliza=c.get("baliza") is not None and c["baliza"] is b) for c in juego.frente.cajas]
	return {"partes": partes, "baliza": baliza, "cajas": cajas, "transcurrido": time.monotonic() - juego.t_inicio}


def _devolver(juego, d: dict) -> None:
	for nombre, o in _partes(juego).items():
		if o is not None:
			for k, v in d["partes"].get(nombre, {}).items():
				setattr(o, k, v)
	juego.baliza = None
	if d["baliza"] is not None:
		b = juego.baliza = ayudas.Baliza(juego.nav, d["baliza"]["nombre"], d["baliza"]["destino"])
		for k, v in d["baliza"].items():
			if k != "dinamica":
				setattr(b, k, v)
		b.dinamica = ayudas.seguimiento(juego, b.sigue)
	juego.frente.cajas = [dict(c, baliza=juego.baliza if c["baliza"] else None) for c in d["cajas"]]
	juego.t_inicio = time.monotonic() - d["transcurrido"]
	juego.red.anunciado = True                     # los eventos del día ya se dijeron al empezar


# ====================================================================== guardar
def se_puede_guardar(juego) -> bool:
	return juego.info.get("origen") in ORIGENES and getattr(juego.f, "sim", None) is not None and juego.tutorial is None


def escribir(juego, n: int) -> bool:
	"""Guarda la partida en una ranura. Si falla, lo que había en la ranura sigue ahí."""
	try:
		f, sim = juego.f, juego.f.sim
		info = {k: v for k, v in juego.info.items() if k != "ranura" and _es_dato(v)}
		extra = {"jugador": f.jugador_id, "resto": f._acc, "entrada": f._entrada, "info": info, "pantalla": _recordar(juego)}
		cab = {"origen": juego.info["origen"], "mapa": juego.mapa.nombre, "modo": juego.info.get("nombre_modo", ""), "minutos": sim.t / 60.0,
			   "tickets": [[sim.nombre_equipo(e), t] for e, t in sim.tickets.items()],
			   "fecha": datetime.datetime.now().isoformat(timespec="seconds"), **_condiciones()}
		cifrado.escribir_json(_ruta(n), {"cabecera": cab, "partida": guardado.guardar(sim, f.ficha_mapa, extra)}, sangria=None)
	except Exception:
		log.exception("No se pudo guardar la partida en la ranura %s", n)
		return False
	juego.info["ranura"] = n
	log.info("Partida guardada en la ranura %s", n)
	return True


def guardar(app, juego) -> None:
	"""La opción «Guardar partida» de la pausa: pregunta la ranura solo la primera vez."""
	n = juego.info.get("ranura")
	if n is None:
		app.poner(MenuGuardar(app, juego))
	else:
		_guardar_y_decir(app, juego, n)


def _guardar_y_decir(app, juego, n: int) -> None:
	if escribir(juego, n):
		app.voz.decir(tr("Partida guardada en la ranura {n}.").format(n=n), True, 3)
	else:
		app.sonar("ui_error")
		app.voz.decir(tr("No se ha podido guardar la partida. El motivo está en el registro de la sesión."), True, 4)


class MenuGuardar(Menu):
	"""En qué ranura se guarda esta partida. Al elegir una ocupada, pregunta antes de sustituirla."""

	def __init__(self, app, juego):
		self.juego = juego
		super().__init__(app, tr("Guardar partida: elige una ranura"), self._ops)

	def _ops(self):
		return [Opcion(lambda n=n: texto_ranura(n), lambda n=n: self._elegir(n), lambda n=n: self._ayuda(n)) for n in range(1, RANURAS + 1)]

	def _ayuda(self, n: int) -> str:
		if leer_cabecera(n)[0] == VACIA:
			return tr("Guarda aquí la partida. Las siguientes veces se guardará en esta ranura sin preguntar.")
		return (detalle_ranura(n) + " " + tr("Si la eliges, tu partida sustituye a la que hay; pregunta antes.")).strip()

	def _elegir(self, n: int) -> None:
		if leer_cabecera(n)[0] == VACIA:
			self._guardar(n)
		else:
			confirmar(self.app, tr("{r}. ¿Sustituirla por la partida de ahora?").format(r=texto_ranura(n)), lambda: self._guardar(n))

	def _guardar(self, n: int) -> None:
		self.app.quitar(self)
		_guardar_y_decir(self.app, self.juego, n)


# ====================================================================== cargar
def cargar(app, n: int):
	"""Sigue la partida de una ranura. Devuelve la pantalla de la partida, o None si no se puede (y dice por qué)."""
	estado, cab = leer_cabecera(n)
	motivo = {VACIA: tr("La ranura {n} está vacía.").format(n=n),
			  DANADA: tr("La partida de la ranura {n} está dañada y no se puede leer.").format(n=n)}.get(estado) or por_que_no(cab)
	if motivo:
		app.sonar("ui_error")
		app.voz.decir(motivo, True, 3)
		return None
	app.voz.decir(tr("Cargando la partida de {m}...").format(m=cab.get("mapa", "")), True, 3)
	pygame.event.pump()
	try:
		datos = cifrado.leer_json(_ruta(n))["partida"]
		sim, extra = guardado.cargar(datos)
		return partida.reanudar_local(app, sim, datos["ficha"], extra, dict(extra["info"], ranura=n, cargada=True),
									  lambda juego: _devolver(juego, extra["pantalla"]))
	except Exception:
		log.exception("No se pudo cargar la ranura %s", n)
		app.sonar("ui_error")
		app.voz.decir(tr("No se ha podido cargar la partida. La ranura no se ha tocado y el motivo está en el registro de la sesión."), True, 4)
		return None


class MenuCargar(Menu):
	def __init__(self, app):
		super().__init__(app, tr("Cargar partida"), self._ops)

	def _ops(self):
		return [Opcion(lambda n=n: texto_ranura(n), lambda n=n: cargar(self.app, n), lambda n=n: self._ayuda(n)) for n in range(1, RANURAS + 1)]

	def _ayuda(self, n: int) -> str:
		if leer_cabecera(n)[0] == VACIA:
			return tr("Aquí no hay ninguna partida. Para guardar una, pulsa Escape durante una partida rápida o una batalla histórica y elige «Guardar partida».")
		return (detalle_ranura(n) + " " + tr("Intro sigue la partida en el punto en que la guardaste. La ranura no se borra.")).strip()
