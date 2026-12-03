"""Pruebas del terremoto (Max) con el modelo real y la app de Flask. Desde implementar-Flask-Mesa/:

    python -m pytest test_earthquake.py -v
"""
import os
import unittest
from unittest.mock import patch

import app as servidor
import earthquake as eq
from proceso_electoral_mflask import ProcesoElectoralModel

SEMILLA = 7
CONTRACT_STATES = {"waiting_verification", "verifying", "waiting_booth", "in_booth", "at_ballot_box"}


def correr(model, pasos, hasta=None):
    """Simula a Unity: cada minuto reporta que todos llegaron a su destino. Regresa las respuestas."""
    respuestas = []
    for _ in range(pasos):
        previos = respuestas[-1]["agents"] if respuestas else []
        reportes = {a["id"]: {"status": "arrived", "physical_x": a["target_x"], "physical_y": a["target_y"]}
                    for a in previos}
        model.leer_reportes({"api_version": "1.1", "ack_step": model.current_step, "agents": reportes, "events": []})
        model.step()
        respuestas.append(model.generar_respuesta_sync(unity=True))
        if hasta is not None and hasta(model):
            break
    return respuestas


def eventos(respuestas, nombre):
    return [e for r in respuestas for e in r["events"] if e.get("event") == nombre]


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BALLOT_THEFT_MODE="off", ELECTION_CLOSE_MINUTE=""))

    def modelo_al_temblar(self, n=15):
        m = ProcesoElectoralModel(num_votantes=n, rng=SEMILLA)
        resp = correr(m, 40, hasta=lambda m: m._votacion_suspendida)
        return m, resp


class TerremotoTest(Base):
    def test_external_event_has_the_contract_shape(self):
        m, resp = self.modelo_al_temblar()
        ev = next(e for e in resp[-1]["events"] if e.get("event") == "external_event")
        self.assertEqual({"event": "external_event", "type": "earthquake", "t": ev["t"]}, ev)
        self.assertIsInstance(ev["t"], float)
        self.assertTrue(10 <= ev["t"] <= 25)
        self.assertEqual(int(ev["t"]), m.quake_step, "guarda el minuto en que tembló")

    def test_one_evacuated_per_voter_in_the_hall_in_id_order(self):
        m, resp = self.modelo_al_temblar()
        evac = [e for e in resp[-1]["events"] if e.get("event") == "evacuated"]
        self.assertTrue(evac, "con esta semilla hay gente adentro al temblar")
        ids = [e["agent_id"] for e in evac]
        self.assertEqual(sorted(ids, key=int), ids)
        for e in evac:
            self.assertIn(e["from_state"], CONTRACT_STATES)
            self.assertEqual(set(e), {"event", "agent_id", "from_state", "t"})
        estados = {a["id"]: a for a in resp[-1]["agents"]}
        for i in ids:
            self.assertEqual("evacuated", estados[i]["state"])
            self.assertEqual([17, 12], [estados[i]["target_x"], estados[i]["target_y"]])
        self.assertTrue(all(isinstance(int(i), int) for i in ids), "solo votantes, no funcionarios")

    def test_voting_is_suspended_not_closed(self):
        m, _ = self.modelo_al_temblar()
        self.assertEqual(0, len(m.fila_verificacion) + len(m.fila_mampara) + len(m.fila_casilla))
        self.assertTrue(all(f.estado == "Evacuando" for f in m.funcionarios))
        self.assertTrue(all(m.mamparas) and all(c.disponible for c in m.casillas))
        self.assertFalse([v for v in m.votantes if v.vivo and v.estado == "En camino"])
        self.assertIsNone(m.motivo_cierre, "al temblar no se cierra: lo decide la revisión")

    def test_does_not_close_while_inspecting(self):
        m, _ = self.modelo_al_temblar()
        resp = correr(m, eq.INSPECCION_MIN - 1)
        self.assertIsNone(m.motivo_cierre)
        self.assertFalse(eventos(resp, "polls_closed"))
        self.assertFalse(eventos(resp, "inspection"))


class InspeccionTest(Base):
    def test_resumed_officials_go_back_and_voters_return(self):
        m, _ = self.modelo_al_temblar()
        evacuados = list(m.evacuados)
        m.eventos_minuto.clear()
        eq.inspeccion(m, seguro=True)
        ev = m.eventos_minuto[0]
        self.assertEqual({"event": "inspection", "minutes": 0, "result": "resumed", "t": ev["t"]}, ev)
        self.assertFalse(m._votacion_suspendida)
        self.assertTrue(all(f.libre for f in m.funcionarios), "regresan a sus mesas")
        regresan = [v for v in evacuados if v.estado == "En camino"]
        self.assertTrue(regresan, "con esta semilla alguien regresa")
        for v in regresan:
            self.assertTrue(v.vivo)
            self.assertEqual([10, 1], v.celda_destino)
            # Sin llegada agendada: llegadas.decidir_en_entrada (José) lo hace decidir en la entrada
            self.assertIsNone(v.evento_pendiente)

    def test_closed_uses_the_unsafe_close(self):
        m, _ = self.modelo_al_temblar()
        evacuados = list(m.evacuados)
        m.eventos_minuto.clear()
        eq.inspeccion(m, seguro=False)
        self.assertEqual(["inspection", "polls_closed"], [e["event"] for e in m.eventos_minuto])
        self.assertEqual("closed", m.eventos_minuto[0]["result"])
        self.assertEqual("unsafe", m.eventos_minuto[1]["reason"])
        self.assertEqual("unsafe", m.motivo_cierre)
        self.assertFalse([v for v in evacuados if v.estado == "En camino"])
        self.assertTrue(all(f.estado == "Evacuando" for f in m.funcionarios))

    def test_full_run_resumed_verifies_again_and_reaches_done(self):
        with patch.object(eq, "P_REANUDAR", 1.0):
            m = ProcesoElectoralModel(num_votantes=15, rng=SEMILLA)
            resp = correr(m, 150, hasta=lambda m: m.done)
        self.assertTrue(m.done)
        insp = eventos(resp, "inspection")
        self.assertEqual(1, len(insp))
        self.assertEqual("resumed", insp[0]["result"])
        self.assertTrue(eq.INSPECCION_MIN <= insp[0]["minutes"] <= eq.INSPECCION_MAX)
        despues = [e for e in eventos(resp, "verification_started") if e["t"] > insp[0]["t"]]
        self.assertTrue(despues, "los funcionarios vuelven a verificar")
        self.assertEqual("end_of_day", m.motivo_cierre)

    def test_full_run_closed_reaches_done_unsafe(self):
        with patch.object(eq, "P_REANUDAR", 0.0):
            m = ProcesoElectoralModel(num_votantes=15, rng=SEMILLA)
            resp = correr(m, 150, hasta=lambda m: m.done)
        self.assertTrue(m.done)
        cierre = eventos(resp, "polls_closed")
        self.assertEqual([("unsafe", eventos(resp, "inspection")[0]["t"])], [(e["reason"], e["t"]) for e in cierre])


class EarthquakeModeTest(Base):
    def test_modes(self):
        m = ProcesoElectoralModel(num_votantes=3, rng=1)
        self.assertIsNone(eq.elegir_minuto(m.random, "off"))
        self.assertTrue(all(10 <= eq.elegir_minuto(m.random, "always") <= 25 for _ in range(100)))
        hits = sum(eq.elegir_minuto(m.random, "probability") is not None for _ in range(2000))
        self.assertTrue(800 < hits < 1200, hits)

    def test_probability_does_not_change_the_seeded_run(self):
        siempre = ProcesoElectoralModel(num_votantes=5, rng=3)
        with patch.object(eq, "leer_earthquake_mode", lambda: "probability"):
            probabilidad = ProcesoElectoralModel(num_votantes=5, rng=3)
        self.assertEqual(siempre.random.getstate(), probabilidad.random.getstate(), "misma semilla, mismos sorteos")

    def test_flask_init_reads_earthquake_mode(self):
        cliente = servidor.app.test_client()
        cliente.post("/init", json={"api_version": "1.1", "num_voters": 5, "earthquake_mode": "off"})
        self.assertIsNone(servidor.modelo_actual.quake_step)
        cliente.post("/init", json={"api_version": "1.1", "num_voters": 5})
        self.assertTrue(10 <= servidor.modelo_actual.quake_step <= 25)

    def test_flask_sync_sends_the_quake_to_unity(self):
        cliente = servidor.app.test_client()
        cliente.post("/init", json={"api_version": "1.1", "num_voters": 15, "seed": SEMILLA})
        agentes, vistos, ack = [], [], 0
        for _ in range(40):                      # ack = el último step recibido, como Unity
            r = cliente.post("/sync", json={
                "api_version": "1.1", "ack_step": ack, "events": [], "crowd_costs": [],
                "agents": {a["id"]: {"status": "arrived", "physical_x": a["target_x"], "physical_y": a["target_y"]}
                           for a in agentes}}).get_json()
            agentes, ack = r["agents"], r["step"]
            vistos += [e for e in r["events"] if e.get("event") in ("external_event", "evacuated")]
        self.assertEqual("earthquake", vistos[0]["type"])
        self.assertTrue(any(e["event"] == "evacuated" for e in vistos))


if __name__ == "__main__":
    unittest.main()
