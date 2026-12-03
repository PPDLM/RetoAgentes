import io
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from random import Random
from unittest.mock import patch

import app as servidor
import llegadas
from perfiles_llegadas import PERFILES_LLEGADAS
from proceso_electoral_mflask import Casilla, ProcesoElectoralModel


class RoboBoletasTest(unittest.TestCase):
    def setUp(self):
        salida = redirect_stdout(io.StringIO())
        salida.__enter__()
        self.addCleanup(salida.__exit__, None, None, None)
        # Llegadas de José comprimidas a 40 min (antes: una cada 1-4 min), para que haya votos antes del sismo
        for parche in (patch.dict(os.environ, VOTING_PROFILE="demo"), patch.dict(PERFILES_LLEGADAS["demo"], T=40)):
            parche.start()
            self.addCleanup(parche.stop)

    def crear_modelo(self, modo="off", semilla=73):
        with patch.dict(os.environ, BALLOT_THEFT_MODE=modo):
            return ProcesoElectoralModel(num_votantes=15, rng=semilla)

    def depositar(self, modelo, *votos):
        disponibles = (v for v in modelo.votantes if v.estado != "Finalizado")
        for voto, votante in zip(votos, disponibles, strict=False):
            llegadas.sacar_de_llegadas(modelo, votante)
            votante.recurso_asignado = 0
            votante.voto = voto
            votante.estado = "En casilla"
            votante.finalizar_casilla()

    def incidentes(self, modelo):
        return [e for e in modelo.historial_unity if e.get("event") == "ballots_stolen"]

    def verificar_conteo(self, modelo):
        tally = modelo.obtener_tally()
        self.assertEqual(tally["valid"], sum(tally["by_candidate"].values()))
        self.assertEqual(tally["deposited"], tally["valid"] + tally["null_votes"])
        self.assertEqual(modelo.obtener_estadisticas()["finalizados"], tally["deposited"] + modelo.votos_robados)
        self.assertGreaterEqual(min(tally["null_votes"], *tally["by_candidate"].values()), 0)
        return tally

    def test_jornada_normal_y_off(self):
        modelo = self.crear_modelo(semilla=201)
        # Con las llegadas de José se corre la jornada completa (antes bastaban 25 min)
        for _ in range(200):
            if modelo.done:
                break
            modelo.leer_reportes({"agents": [
                {"id": v.unique_id, "arrived": True, "pos": v.celda_destino}
                for v in modelo.votantes if v.vivo and v.orden == "move"
            ]})
            modelo.step()
        self.assertFalse(self.incidentes(modelo))
        self.assertGreater(self.verificar_conteo(modelo)["deposited"], 0)

    def test_urna_vacia_y_una_boleta(self):
        modelo = self.crear_modelo("demo")
        modelo._intentar_robo_boletas()
        self.assertFalse(self.incidentes(modelo))
        self.depositar(modelo, "Candidato A")
        modelo._intentar_robo_boletas()
        self.assertEqual(self.verificar_conteo(modelo)["deposited"], 0)
        self.assertEqual(modelo.votos_robados, 1)

    def test_validos_nulos_y_limites_de_muestreo(self):
        for votos in (["A"] * 10 + ["B"] * 10, ["A"] * 8 + ["B"] * 8 + ["Voto Nulo"] * 4, ["Voto Nulo"] * 10):
            perdio_nulos = False
            for semilla in range(40):
                urna = Casilla(1, ["A", "B"])
                for voto in votos:
                    urna.registrar_voto(voto)
                perdidos = urna.sustraer_boletas(Random(semilla))
                self.assertLessEqual(perdidos, len(votos))
                self.assertGreaterEqual(perdidos, 1)
                self.assertEqual(urna.depositados, len(votos) - perdidos)
                self.assertGreaterEqual(min(urna.votos_nulos, *urna.votos.values()), 0)
                self.assertLessEqual(urna.votos_nulos, votos.count("Voto Nulo"))
                perdio_nulos |= urna.votos_nulos < votos.count("Voto Nulo")
            self.assertEqual(perdio_nulos, "Voto Nulo" in votos)

    def test_un_incidente_y_la_votacion_continua(self):
        modelo = self.crear_modelo("demo")
        self.depositar(modelo, "Voto Nulo", "Candidato A", "Candidato B")
        estadisticas = modelo.obtener_estadisticas()["outcomes"]
        modelo._intentar_robo_boletas()
        self.assertEqual(modelo.obtener_estadisticas()["outcomes"], estadisticas)
        antes = self.verificar_conteo(modelo)["deposited"]
        self.depositar(modelo, "Candidato C")
        modelo._intentar_robo_boletas()
        self.assertEqual(len(self.incidentes(modelo)), 1)
        self.assertEqual(self.verificar_conteo(modelo)["deposited"], antes + 1)
        self.assertTrue(modelo.puerta_abierta)

    def test_no_hay_robo_durante_suspension_o_cierre(self):
        for sismo in (False, True):
            with self.subTest(sismo=sismo):
                modelo = self.crear_modelo("demo")
                self.depositar(modelo, "Voto Nulo")
                if sismo:
                    modelo.evento_terremoto()
                    next(v for v in modelo.votantes if v.estado == "En camino").vivo = True
                else:
                    modelo.puerta_abierta = False
                modelo._intentar_robo_boletas()
                self.assertFalse(self.incidentes(modelo))
                self.assertEqual(self.verificar_conteo(modelo)["deposited"], 1)

    def test_http_demo_replay_y_reinicio(self):
        layout = Path(servidor.__file__).with_name("hall_layout.json")
        with (
            patch.object(servidor, "RUTA_HALL_LAYOUT", layout),
            patch.object(servidor, "modelo_actual", None),
            patch.dict(os.environ, BALLOT_THEFT_MODE="demo"),
        ):
            cliente = servidor.app.test_client()
            self.assertEqual(cliente.get("/health").status_code, 200)

            # Como Unity: reporta que cada agente llegó a su destino. Con las llegadas de José primero
            # caminan de la puerta a la entrada, y solo con timeouts no alcanza a haber votos antes del sismo.
            def reportes(anterior):
                return [{"id": a["id"], "arrived": True, "pos": [a["target_x"], a["target_y"]]}
                        for a in anterior["agents"]]

            trazas = []
            for _ in range(2):
                # Jornada de 15 votantes con robo antes del sismo. Con las llegadas de José (Poisson por minuto
                # y caminata de la puerta a la entrada) la semilla 201 ya no tiene votos a tiempo; la 2 sí.
                inicial = cliente.post("/init", json={"rng": 2, "num_voters": 15})
                self.assertEqual(inicial.status_code, 200)
                self.assertEqual(inicial.json["step"], 0)
                self.assertEqual(servidor.modelo_actual.votos_robados, 0)
                self.assertEqual(inicial.json["tally"], {"closed": False, "deposited": 0})
                traza = []
                anterior = inicial.json
                for ack in range(25):
                    if ack == 23:
                        def sincronizar(_):
                            return servidor.app.test_client().post(
                                "/sync", json={"ack_step": 23, "agents": reportes(anterior)})

                        with ThreadPoolExecutor(max_workers=4) as ejecutor:
                            respuesta, *reintentos = ejecutor.map(sincronizar, range(4))
                        for reintento in reintentos:
                            self.assertEqual(reintento.status_code, 200)
                            self.assertEqual(reintento.json, respuesta.json)
                    else:
                        respuesta = cliente.post("/sync", json={"ack_step": ack, "agents": reportes(anterior)})
                    self.assertEqual(respuesta.status_code, 200)
                    anterior = respuesta.json
                    self.assertEqual(respuesta.json["step"], ack + 1)
                    self.assertEqual(respuesta.json["simulated_time"], ack + 1)
                    self.assertEqual(set(respuesta.json["tally"]), {"closed", "deposited"})
                    traza.append(respuesta.json)
                    for evento in respuesta.json["events"]:
                        if evento.get("event") == "ballots_stolen":
                            self.assertEqual(evento, {"event": "ballots_stolen", "t": ack + 1, "station_id": "C1", "votes_lost": 1})
                            replay = cliente.post("/sync", json={"ack_step": ack})
                            self.assertEqual(replay.json, respuesta.json)
                            self.assertEqual(servidor.modelo_actual.votos_robados, 1)
                            self.assertEqual(len(self.incidentes(servidor.modelo_actual)), 1)
                    self.verificar_conteo(servidor.modelo_actual)
                self.assertEqual(len(self.incidentes(servidor.modelo_actual)), 1)
                trazas.append(traza)
            self.assertEqual(*trazas)
            self.assertEqual(cliente.post("/sync", json={"ack_step": 99}).status_code, 409)
            # Después del sismo la casilla espera la revisión (10-20 min) y, si se sigue, a los que regresan
            for ack in range(25, 120):
                final = anterior = cliente.post("/sync", json={"ack_step": ack, "agents": reportes(anterior)}).json
                if final["done"]:
                    break
            self.assertTrue(final["done"])
            cierre = final["tally"]
            self.assertTrue(cierre["closed"])
            self.assertEqual(cierre["deposited"], cierre["valid"] + cierre["null_votes"])
            self.assertEqual(cierre["valid"], sum(cierre["by_candidate"].values()))

    def test_state_sync_acepta_reportes_de_unity(self):
        with patch.object(servidor, "modelo_actual", None), patch.dict(os.environ, BALLOT_THEFT_MODE="demo"):
            cliente = servidor.app.test_client()
            inicio = cliente.post("/init", json={"api_version": "1.1", "num_voters": 15, "seed": 73}).json
            self.assertEqual(inicio["agents"], [])
            self.assertEqual(inicio["sim"]["total_voters"], 15)
            # Con las llegadas de José primero caminan de la puerta (D_IN) a la entrada: Unity reporta que
            # llegaron hasta que un funcionario llama al primero a su mesa de verificación
            verificadores = [list(c) for c in servidor.modelo_actual.mapa_celdas["verificadores"]]
            respuesta, llamados = inicio, []
            for ack in range(30):
                reportes = {a["id"]: {"status": "arrived", "physical_x": a["target_x"], "physical_y": a["target_y"]}
                            for a in respuesta["agents"]}
                respuesta = cliente.post("/sync", json={"api_version": "1.1", "ack_step": ack, "agents": reportes}).json
                llamados = [a for a in respuesta["agents"] if [a["target_x"], a["target_y"]] in verificadores]
                if llamados:
                    break
            self.assertTrue(llamados)
            agente = llamados[0]
            x, y = agente["target_x"], agente["target_y"]
            ack += 1
            peticion = {
                "api_version": "1.1", "ack_step": ack,
                "agents": {agente["id"]: {"status": "arrived", "physical_x": x, "physical_y": y}},
                "events": [{"event": "arrived_at_target", "agent_id": agente["id"], "target_x": x, "target_y": y}],
                "crowd_costs": [{"x": x, "y": y, "cost": 2.0}],
            }
            segundo = cliente.post("/sync", json=peticion).json
            self.assertEqual(segundo["sim_time"], ack + 1)
            self.assertEqual(next(a for a in segundo["agents"] if a["id"] == agente["id"])["state"], "verifying")
            self.assertEqual(servidor.modelo_actual.crowd_costs, {f"{x},{y}": 2.0})
            eventos = [e for e in segundo["events"] if e["event"] == "verification_started"]
            self.assertEqual(len(eventos), 1)
            self.assertEqual(eventos[0]["agent_id"], agente["id"])
            self.assertEqual(eventos[0]["station_id"], f"V{verificadores.index([x, y]) + 1}")
