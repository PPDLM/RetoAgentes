import os
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

import app as servidor
import earthquake
import llegadas
import proceso_electoral_mflask as electoral


class CierrePrepTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BALLOT_THEFT_MODE="off", ELECTION_CLOSE_MINUTE=""))

    def crear(self, n=0, **opciones):
        return electoral.ProcesoElectoralModel(num_votantes=n, rng=201, con_terremoto=False, **opciones)

    def avanzar_hasta_done(self, modelo):
        for _ in range(150):
            if modelo.done:
                return
            modelo.step()
        self.fail("La jornada no terminó")

    def test_ordinario_drena_filas_y_cancela_llegadas(self):
        modelo = self.crear(5, minuto_cierre=2)
        dentro, *pendientes = list(modelo.votantes)
        llegadas.sacar_de_llegadas(modelo, dentro)
        dentro.estado = "Esperando verificación"
        modelo.fila_verificacion.append(dentro)
        modelo.step()
        modelo.step()
        self.assertEqual(modelo.motivo_cierre, "end_of_day")
        self.assertIn(dentro, modelo.fila_verificacion)
        self.assertTrue(all(not v.vivo and v.evento_pendiente is None for v in pendientes))
        self.assertIsNone(modelo.acta)
        modelo.asignar_verificadores()
        self.avanzar_hasta_done(modelo)
        respuesta = modelo.generar_respuesta_sync()
        self.assertEqual(respuesta["stats"]["outcomes"], {"finished": 1, "abandoned": 0, "evacuated": 0, "not_arrived": 4})
        self.assertGreater(respuesta["stats"]["avg_minutes"], 0)
        self.assertEqual(respuesta["stats"]["by_state"], {})
        self.assertEqual(respuesta["tally"]["deposited"], 1)

    def test_escrutinio_valido_nulo_y_robo_total(self):
        for robados in (0, 2):
            with self.subTest(robados=robados):
                modelo = self.crear(2)
                for votante, voto in zip(list(modelo.votantes), ("Candidato A", "Voto Nulo"), strict=True):
                    llegadas.sacar_de_llegadas(modelo, votante)
                    votante.estado, votante.recurso_asignado, votante.voto = "En casilla", 0, voto
                    votante.finalizar_casilla()
                    votante.vivo = False
                if robados:
                    with patch.object(electoral, "BALLOT_LOSS_PROBABILITY", 1):
                        modelo.votos_robados = modelo.casillas[0].sustraer_boletas(modelo.random)
                self.avanzar_hasta_done(modelo)
                tally = modelo.obtener_tally()
                self.assertEqual(tally["deposited"], 2 - robados)
                self.assertEqual(tally["valid"], sum(tally["by_candidate"].values()))
                self.assertEqual(tally["deposited"], tally["valid"] + tally["null_votes"])
                self.assertEqual(tally["null_votes"], 1 if not robados else 0)
                self.assertEqual(modelo.acta.robados, robados)
                self.assertEqual(modelo.acta.urnas, ("C1",))
                self.assertEqual(modelo.obtener_estadisticas()["outcomes"]["finished"], 2)
                with self.assertRaises(FrozenInstanceError):
                    modelo.acta.nulos = 4

    def test_inseguro_espera_evacuacion(self):
        modelo = self.crear(2)
        dentro, fuera = list(modelo.votantes)
        llegadas.sacar_de_llegadas(modelo, dentro)
        dentro.estado = "En mampara"
        dentro.elegir_candidato()
        modelo.evento_terremoto()
        # Al temblar solo se suspende; el cierre por seguridad lo decide la revisión (earthquake.py)
        self.assertIsNone(modelo.motivo_cierre)
        earthquake.inspeccion(modelo, seguro=False)
        self.assertEqual(modelo.motivo_cierre, "unsafe")
        self.assertFalse(fuera.vivo)
        self.assertTrue(dentro.vivo)
        modelo.step()
        self.assertIsNone(modelo.acta)
        self.avanzar_hasta_done(modelo)
        self.assertEqual(modelo.acta.motivo, "unsafe")
        self.assertEqual(modelo.obtener_tally()["deposited"], 0)
        self.assertEqual(modelo.obtener_estadisticas()["outcomes"]["evacuated"], 1)

    def test_prep_primer_intento_reintento_y_agotamiento(self):
        for sorteos, esperado in (([0.0], [True]), ([1.0, 0.0], [False, True]), ([1.0] * 3, [False] * 3)):
            with self.subTest(esperado=esperado):
                modelo = self.crear()
                modelo._transmitir_prep()
                self.assertEqual(modelo.intentos_prep, 0)
                with patch.object(modelo.random, "random", side_effect=sorteos):
                    modelo.step()
                    acta = modelo.acta
                    if not esperado[0]:
                        durante = modelo.generar_respuesta_sync()
                        self.assertFalse(durante["done"])
                        self.assertEqual(durante["tally"], {"closed": False, "deposited": 0})
                        self.assertNotIn("avg_minutes", durante["stats"])
                    self.avanzar_hasta_done(modelo)
                    modelo._transmitir_prep()
                self.assertIs(modelo.acta, acta)
                self.assertEqual(modelo.resultado_prep, esperado[-1])
                prep = [e for e in modelo.historial_unity if e["event"] == "prep_transmitted"]
                self.assertEqual([e["ok"] for e in prep], esperado)
                self.assertEqual([e["attempt"] for e in prep], list(range(1, len(esperado) + 1)))
                self.assertEqual(sum(e["event"] == "polls_closed" for e in modelo.historial_unity), 1)
                self.assertEqual(modelo.generar_respuesta_sync()["stats"]["avg_minutes"], 0.0)

    def test_flask_final_replay_y_reinicio(self):
        self.enterContext(patch.object(servidor, "modelo_actual", None))
        self.enterContext(patch.object(electoral, "PREP_SUCCESS_PROBABILITY", 1.0))
        cliente = servidor.app.test_client()
        carga = {"api_version": "1.1", "seed": 201, "num_voters": 0, "earthquake_mode": "off"}
        self.assertFalse(cliente.post("/init", json=carga).json["done"])
        final = cliente.post("/sync", json={"api_version": "1.1", "ack_step": 0}).json
        self.assertTrue(final["done"])
        self.assertTrue(final["tally"]["closed"])
        self.assertEqual([e["event"] for e in final["events"]], ["polls_closed", "prep_transmitted"])
        self.assertEqual(cliente.post("/sync", json={"ack_step": 0}).json, final)
        siguiente = cliente.post("/sync", json={"ack_step": 1}).json
        self.assertEqual(siguiente["events"], [])
        self.assertEqual(siguiente["tally"], final["tally"])
        self.assertEqual(siguiente["step"], 1)
        nuevo = cliente.post("/init", json=carga).json
        self.assertFalse(nuevo["done"])
        self.assertIsNone(servidor.modelo_actual.acta)
        self.assertEqual(servidor.modelo_actual.intentos_prep, 0)
        actual = servidor.modelo_actual
        invalida = cliente.post("/init", json={**carga, "num_casillas": 0})
        self.assertEqual(invalida.status_code, 400)
        self.assertIs(servidor.modelo_actual, actual)
