"""Pruebas del terremoto con el modelo real y la app de Flask. Desde implementar-Flask-Mesa/:

    python -m unittest test_earthquake -v

Ojo: hoy registrar_evento() de proceso_electoral_mflask.py no acepta recurso= (truena en
verification_started). Eso es de Rodo; aquí solo se parcha DENTRO de las pruebas para poder llegar al sismo.
"""
import os
import unittest

import earthquake as eq
import proceso_electoral_mflask as pe
from proceso_electoral_mflask import ProcesoElectoralModel

_original = ProcesoElectoralModel.registrar_evento


def _registrar_evento_tolerante(self, tipo, votante, mensaje, station_id=None, subtipo=None, **_):
    return _original(self, tipo, votante, mensaje, station_id=station_id, subtipo=subtipo)


CONTRACT_STATES = {"waiting_verification", "verifying", "waiting_booth", "in_booth", "at_ballot_box"}


def setUpModule():
    ProcesoElectoralModel.registrar_evento = _registrar_evento_tolerante


def tearDownModule():
    ProcesoElectoralModel.registrar_evento = _original


def correr(model, pasos, llegar_todos=True):
    """Simula a Unity: cada minuto reporta que todos llegaron a su destino. Regresa las respuestas."""
    respuestas = []
    for _ in range(pasos):
        agentes = [{"id": a["id"], "status": "arrived"} for a in (respuestas[-1]["agents"] if respuestas else [])]
        model.leer_reportes({"ack_step": model.current_step, "agents": agentes if llegar_todos else [], "events": []})
        model.step()
        respuestas.append(model.generar_respuesta_sync())
    return respuestas


def contrato(respuesta):
    return [e for e in respuesta["events"] if "event" in e]


class TerremotoTest(unittest.TestCase):
    def setUp(self):
        self.m = ProcesoElectoralModel(num_votantes=15, rng=7)
        self.resp = correr(self.m, 30)
        self.sismo = next(r for r in self.resp if any(e.get("event") == "external_event" for e in r["events"]))

    def test_external_event_has_the_contract_shape(self):
        ev = contrato(self.sismo)
        self.assertEqual({"event": "external_event", "type": "earthquake", "t": ev[0]["t"]}, ev[0])
        self.assertIsInstance(ev[0]["t"], float)
        self.assertTrue(10 <= ev[0]["t"] <= 25)

    def test_one_evacuated_per_voter_in_the_hall_in_id_order(self):
        evac = [e for e in contrato(self.sismo) if e["event"] == "evacuated"]
        self.assertTrue(evac, "with this seed there is somebody inside at the quake")
        ids = [e["agent_id"] for e in evac]
        self.assertTrue(all(isinstance(i, str) for i in ids))
        self.assertEqual(sorted(ids, key=int), ids)
        for e in evac:
            self.assertIn(e["from_state"], CONTRACT_STATES)
            self.assertEqual(set(e), {"event", "agent_id", "from_state", "t"})
        estados = {a["id"]: a for a in self.sismo["agents"]}
        for i in ids:
            self.assertEqual("evacuated", estados[i]["state"])
            self.assertEqual([17, 12], [estados[i]["target_x"], estados[i]["target_y"]])

    def test_queues_and_resources_are_empty_after_the_quake(self):
        m = ProcesoElectoralModel(num_votantes=15, rng=7)
        correr(m, int(m.quake_step))
        self.assertEqual(0, len(m.fila_verificacion) + len(m.fila_mampara) + len(m.fila_casilla))
        self.assertTrue(all(m.verificadores) and all(m.mamparas) and all(c.disponible for c in m.casillas))
        self.assertFalse([v for v in m.agents if v.vivo and v.estado == "En camino"])


class InspeccionTest(unittest.TestCase):
    def sismo_y_revision(self, seguro):
        m = ProcesoElectoralModel(num_votantes=15, rng=7)
        correr(m, int(m.quake_step))
        evacuados = list(m.evacuados)
        m.eventos_minuto.clear()
        eq.inspeccion(m, seguro=seguro)
        return m, evacuados

    def test_resumed(self):
        m, evacuados = self.sismo_y_revision(True)
        ev = m.eventos_minuto[0]
        self.assertEqual("inspection", ev["event"])
        self.assertEqual("resumed", ev["result"])
        self.assertEqual(int(m.time) - m.quake_step, ev["minutes"])
        regresan = [v for v in evacuados if v.estado == "En camino"]
        self.assertTrue(regresan, "with this seed somebody comes back")
        for v in regresan:
            self.assertTrue(v.vivo)
            self.assertNotIn(str(v.unique_id), m.removed_ids)
            self.assertEqual([10, 1], v.celda_destino)

    def test_returning_voters_queue_again(self):
        m = ProcesoElectoralModel(num_votantes=15, rng=7)
        resp = correr(m, 60)
        insp = [e for r in resp for e in contrato(r) if e["event"] == "inspection"]
        self.assertEqual(1, len(insp))
        self.assertEqual(int(insp[0]["t"]) - m.quake_step, insp[0]["minutes"])
        self.assertTrue(eq.INSPECCION_MIN <= insp[0]["minutes"] <= eq.INSPECCION_MAX)

    def test_closed_nobody_comes_back(self):
        m, evacuados = self.sismo_y_revision(False)
        self.assertEqual("closed", m.eventos_minuto[0]["result"])
        self.assertFalse([v for v in evacuados if v.estado == "En camino"])


class EarthquakeModeTest(unittest.TestCase):
    def test_modes(self):
        m = ProcesoElectoralModel(num_votantes=3, rng=1)
        self.assertIsNone(eq.elegir_minuto(m.random, "off"))
        self.assertTrue(all(10 <= eq.elegir_minuto(m.random, "always") <= 25 for _ in range(100)))
        hits = sum(eq.elegir_minuto(m.random, "probability") is not None for _ in range(2000))
        self.assertTrue(800 < hits < 1200, hits)

    def test_flask_init_reads_earthquake_mode(self):
        os.chdir(os.path.dirname(os.path.abspath(__file__)))   # app.py busca hall_layout.json aquí
        import app
        client = app.app.test_client()
        client.post("/init", json={"num_votantes": 5, "earthquake_mode": "off"})
        self.assertIsNone(app.modelo_actual.quake_step)
        client.post("/init", json={"num_votantes": 5})
        self.assertTrue(10 <= app.modelo_actual.quake_step <= 25)

    def test_flask_sync_sends_the_quake_to_unity(self):
        os.chdir(os.path.dirname(os.path.abspath(__file__)))
        import app
        client = app.app.test_client()
        client.post("/init", json={"num_votantes": 15, "rng": 7})
        agentes, vistos, ack = [], [], 0
        for _ in range(60):                      # ack = el último step recibido, como Unity
            r = client.post("/sync", json={"ack_step": ack, "events": [],
                                           "agents": [{"id": a["id"], "status": "arrived"} for a in agentes]}).get_json()
            agentes, ack = r["agents"], r["step"]
            vistos += [e for e in r["events"] if e.get("event") in ("external_event", "evacuated")]
        self.assertEqual("earthquake", vistos[0]["type"])
        self.assertTrue(any(e["event"] == "evacuated" for e in vistos))


if __name__ == "__main__":
    unittest.main()
