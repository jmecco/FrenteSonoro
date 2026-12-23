"""1.4.12: guardar la partida en una de las diez ranuras y seguirla en el mismo punto."""
import json
import math

import pygame
import pytest

from juego.ia.bots import Comandante
from juego.interfaz import partidas_guardadas as pg
from juego.mundo import catalogo
from juego.nucleo import cifrado
from juego.simulacion import guardado, modos
from juego.simulacion.entidades import Entrada
from juego.simulacion.simulacion import Simulacion


def _sim(mapa="valle_del_trigo", modo="conquista", bots=6):
	s = Simulacion(catalogo.construir(catalogo.ficha(mapa)), None, {"tickets": 100, "prisioneros": True, "heridas": True}, semilla=5)
	ia = Comandante(s, "normal")
	j = s.añadir_soldado("Ana", "A", False, "asalto")
	j.escuadra = 1
	ia.crear_bots("A", bots - 1, escuadra_jugador=1, con_jugador=j.id, peloton=3)
	ia.crear_bots("B", bots)
	s.poner_modo(modos.crear(modo))
	return s


def _jugar(s, segundos) -> list:
	"""Unos segundos con el jugador andando, girando y disparando. Devuelve todo lo que pasa, paso a paso."""
	yo = next(x for x in s.soldados.values() if not x.es_bot)
	out = []
	for _ in range(int(segundos * 30)):
		if not yo.vivo and s.ticks % 30 == 0:
			s.aparecer(yo)
		s.entrada(yo.id, Entrada(adelante=float(s.ticks // 90 % 2), giro_delta=1.5, disparo=s.ticks // 40 % 3 == 0))
		s.paso()
		out.append(json.dumps([[[x.id, x.pos, x.vida, x.vivo, x.rumbo] for x in s.soldados.values()], [[v.id, v.pos, v.vida] for v in s.vehiculos.values()],
							   s.tickets, s.viento, s.sacar_eventos()], default=str))
	return out


def _por_json(foto):
	return json.loads(json.dumps(foto))


@pytest.mark.parametrize("mapa, modo", [("valle_del_trigo", "conquista"), ("h_stalingrado", "equipos")])
def test_la_partida_cargada_sigue_igual(mapa, modo):
	s = _sim(mapa, modo)
	_jugar(s, 40)
	assert s.frente.destruccion.romper(s.mapa.destructibles[0]["id"])       # un muro roto, un cráter y humo, a medio partido
	s.mapa.añadir_crater(300.0, 300.0, 4.0, 1.0)
	s.mapa.humos.append((310.0, 300.0, 8.0, s.t + 60))
	_jugar(s, 2)
	foto = _por_json(guardado.guardar(s, catalogo.ficha(mapa)))
	crateres, obstaculos = list(s.mapa.crateres), list(s.mapa.obstaculos)
	original = _jugar(s, 15)
	otra, _ = guardado.cargar(foto)
	assert otra is not s and otra.mapa.crateres == crateres and otra.mapa.obstaculos == obstaculos
	assert _jugar(otra, 15) == original


def test_rutas_calculadas_antes_de_una_obra():
	"""Una obra cambia los costes de las celdas pero no rehace las rutas ya calculadas: al cargar tienen que ser las viejas."""
	from juego.mundo.mapa import Obstaculo
	s = _sim()
	s.sacar_eventos()
	b = s.banderas[0]["pos"]
	viejo = list(s.nav.campo(b, "rueda"))
	for k in range(6):
		x, y = b[0] + 16 + 8 * k, b[1] + 16
		s.mapa.poner_obstaculo(Obstaculo(x, y, 2.0, 1.2, "sacos", s.mapa.altura(x, y), "tierra", f"obra{k}"))
	s.nav.olvidar_costes(campos=False)
	nuevo = s.nav.calcular_campo(s.nav.celda(b[0], b[1]), s.nav._coste_celda("rueda"))
	assert nuevo != viejo
	otra, _ = guardado.cargar(_por_json(guardado.guardar(s, catalogo.ficha("valle_del_trigo"))))
	assert otra.nav.campo(b, "rueda") == viejo
	assert otra.nav._costes["rueda"] == s.nav._costes["rueda"]
	assert sum(o.ident.startswith("obra") for o in otra.mapa.obstaculos) == 6


def test_solo_clases_de_la_partida():
	s = _sim(bots=2)
	s.raro = object()
	with pytest.raises(guardado.FotoNoValida):
		guardado.guardar(s, {})
	del s.raro
	foto = _por_json(guardado.guardar(s, catalogo.ficha("valle_del_trigo")))
	n = next(i for i, o in enumerate(foto["objetos"]) if o[0] == "o")
	foto["objetos"][n][1] = "os.system"
	with pytest.raises(guardado.FotoNoValida):
		guardado.cargar(foto)


# ====================================================================== con la pantalla de la partida
def _tecla(app, k):
	app.paso(1 / 60, [pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode="")])
	app.paso(1 / 60, [pygame.event.Event(pygame.KEYUP, key=k, mod=0)])


def _cuadros(app, n):
	for _ in range(n):
		app.paso(1 / 30, [])


def _opcion(app, texto):
	"""Va a una opción del menú de arriba y pulsa Intro."""
	m = app.pila[-1]
	m.pos = next(i for i, o in enumerate(m.opciones) if o.texto_completo().startswith(texto))
	_tecla(app, pygame.K_RETURN)


@pytest.fixture
def en_partida(app_robot, data_temporal):
	from juego.interfaz import partida
	from juego.interfaz.pantallas import MenuPrincipal
	app = app_robot
	app.poner(MenuPrincipal(app))
	j = partida.iniciar_local(app, catalogo.ficha("valle_del_trigo"), "conquista", bots=3, peloton=1, tickets=80, origen="rapida")
	_cuadros(app, 5)
	j.aparecer("base", "asalto")
	_cuadros(app, 60)
	assert j.yo["vivo"] and app.pila[-1] is j
	return app, j


def _hablado(app, texto):
	return any(texto in t for t in app.voz.registro[-6:])


def test_guardar_pregunta_la_ranura_solo_la_primera_vez(en_partida):
	app, j = en_partida
	_tecla(app, pygame.K_ESCAPE)
	_opcion(app, "Guardar partida")
	assert isinstance(app.pila[-1], pg.MenuGuardar) and _hablado(app, "Ranura 1, vacía, 1 de 11")
	_opcion(app, "Ranura 3")
	assert app.voz.registro[-1] == "Partida guardada en la ranura 3."
	assert pg.texto_ranura(3).startswith("Ranura 3, partida rápida, " + j.mapa.nombre + ", guardada por última vez el ")
	t = pg.leer_cabecera(3)[1]["minutos"]
	_tecla(app, pygame.K_ESCAPE)                    # vuelve a la partida
	_cuadros(app, 60)
	_tecla(app, pygame.K_ESCAPE)
	_opcion(app, "Guardar partida")
	assert not isinstance(app.pila[-1], pg.MenuGuardar) and app.voz.registro[-1] == "Partida guardada en la ranura 3."
	assert pg.leer_cabecera(3)[1]["minutos"] > t
	assert [pg.leer_cabecera(n)[0] for n in range(1, 11)].count(pg.VACIA) == 9


def test_ranura_ocupada_pregunta_antes_de_sustituir(en_partida):
	app, j = en_partida
	assert pg.escribir(j, 2)
	del j.info["ranura"]
	antes = pg._ruta(2).read_bytes()
	_tecla(app, pygame.K_ESCAPE)
	_opcion(app, "Guardar partida")
	_opcion(app, "Ranura 2")
	assert "¿Sustituirla" in app.voz.registro[-1]
	_opcion(app, "No")
	assert pg._ruta(2).read_bytes() == antes and "ranura" not in j.info
	_opcion(app, "Ranura 2")
	_opcion(app, "Sí")
	assert j.info["ranura"] == 2 and app.voz.registro[-1] == "Partida guardada en la ranura 2."


def test_cargar_desde_el_menu_principal(en_partida):
	from juego.interfaz import ayudas
	app, j = en_partida
	v = next(v for v in j.estado["vehiculos"] if v["equipo"] == "A")
	sigue = ("vehiculo", v["id"])
	j.baliza = ayudas.Baliza(j.nav, "el camión", v["pos"], "pie", ayudas.seguimiento(j, sigue), sigue)
	j.frente.cajas = [{"nombre": "caja", "pos": [1.0, 2.0, 0.0], "t0": 0.0, "hasta": math.inf, "proximo": 99.0, "baliza": j.baliza}]
	j.red.contador._c(j.jid)["bajas"] = 4
	assert pg.escribir(j, 1)
	antes, t, minutos = j.f.estado, j.t, j.t_inicio
	j.salir_partida()
	assert "Cargar partida" in [o.texto_completo() for o in app.pila[-1].opciones]
	_opcion(app, "Cargar partida")
	assert _hablado(app, "Ranura 1, partida rápida")
	_opcion(app, "Ranura 2")
	assert app.voz.registro[-1] == "La ranura 2 está vacía."
	_opcion(app, "Ranura 1")
	k = app.pila[-1]
	assert type(k).__name__ == "PantallaJuego" and k is not j
	assert _hablado(app, "Partida cargada") and _hablado(app, "pulsa cualquier tecla")
	assert json.dumps(k.f.estado, default=str) == json.dumps(antes, default=str)
	assert k.t == pytest.approx(t, abs=0.2) and k.t_inicio == pytest.approx(minutos, abs=5)
	assert k.baliza.nombre == "el camión" and k.baliza.dinamica() == v["pos"] and k.frente.cajas[0]["baliza"] is k.baliza
	assert k.red.contador.cuentas[k.jid]["bajas"] == 4 and k.info["ranura"] == 1
	# Parada hasta pulsar una tecla; después sigue, y se vuelve a guardar en la misma ranura sin preguntar.
	paso = k.f.sim.ticks
	_cuadros(app, 10)
	assert k.f.sim.ticks == paso
	_tecla(app, pygame.K_SPACE)
	_cuadros(app, 10)
	assert k.f.sim.ticks > paso
	_tecla(app, pygame.K_ESCAPE)
	_opcion(app, "Guardar partida")
	assert app.voz.registro[-1] == "Partida guardada en la ranura 1."
	assert k.info["revancha"] is not None and k.info["parametros"]["bots"] == 3
	k.salir_partida()


def test_guardada_mientras_esperas_para_aparecer(app_robot, data_temporal):
	from juego.interfaz import partida
	from juego.interfaz.pantallas import MenuPrincipal
	app = app_robot
	app.poner(MenuPrincipal(app))
	j = partida.iniciar_local(app, catalogo.ficha("valle_del_trigo"), "conquista", bots=2, peloton=0, origen="historica")
	_cuadros(app, 5)
	assert type(app.pila[-1]).__name__ == "MenuAparicion"
	_tecla(app, pygame.K_ESCAPE)
	_opcion(app, "Guardar partida")
	_opcion(app, "Ranura 10")
	assert pg.texto_ranura(10).startswith("Ranura 10, batalla histórica, ")
	j.salir_partida()
	k = pg.cargar(app, 10)
	_cuadros(app, 5)
	assert k is not None and type(app.pila[-1]).__name__ == "MenuAparicion"
	k.salir_partida()


def test_otra_version_otros_mods_y_ranura_dañada(en_partida):
	app, j = en_partida
	assert pg.escribir(j, 1)
	j.salir_partida()
	d = cifrado.leer_json(pg._ruta(1))
	for cambio, dice in (({"version": "1.0.0"}, "versión 1.0.0"), ({"mods": [["otro", "1"]]}, "otros mods activos: otro")):
		cifrado.escribir_json(pg._ruta(1), {**d, "cabecera": {**d["cabecera"], **cambio}})
		assert pg.cargar(app, 1) is None and dice in app.voz.registro[-1]
		assert pg._ruta(1).exists()
	cifrado.escribir_json(pg._ruta(1), {**d, "partida": {"formato": guardado.FORMATO}})
	assert pg.cargar(app, 1) is None and "No se ha podido cargar" in app.voz.registro[-1]
	pg._ruta(1).write_text("{", encoding="utf-8")
	assert "dañada" in pg.texto_ranura(1)
	assert pg.cargar(app, 1) is None and "dañada" in app.voz.registro[-1]


def test_solo_partida_rapida_y_batallas_historicas(app_robot, data_temporal):
	from juego.interfaz import partida
	from juego.interfaz.pantallas import MenuPartidaRapida, MenuPrincipal
	app = app_robot
	app.poner(MenuPrincipal(app))
	partida.iniciar_local(app, catalogo.ficha("campo_instruccion"), "entrenamiento", bots=0)
	app.pila[-1]._pausa()
	assert not any(o.texto == "Guardar partida" for o in app.pila[-1].opciones)
	app.volver_al_principal()
	vistos = []
	original, partida.iniciar_local = partida.iniciar_local, lambda *a, **k: vistos.append(k["origen"])
	try:
		MenuPartidaRapida(app)._empezar()
		MenuPartidaRapida(app, historicas=True)._empezar()
	finally:
		partida.iniciar_local = original
	assert vistos == ["rapida", "historica"]
