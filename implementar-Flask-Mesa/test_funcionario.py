import io
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import app as servidor
import proceso_electoral_mflask as electoral
from proceso_electoral_mflask import Funcionario, ProcesoElectoralModel, Votante


class FuncionarioTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, BALLOT_THEFT_MODE="off", ELECTION_CLOSE_MINUTE=""))

    def crear(self, n=4, **opciones):
        modelo = ProcesoElectoralModel(num_votantes=n, rng=11, con_terremoto=False, **opciones)
        votantes = list(modelo.votantes)
        # Quitamos las llegadas automáticas para armar la fila a mano
        for v in votantes:
            v.evento_pendiente.cancel()
            v.evento_pendiente = None
            v.edad, v.prioridad, v.en_lista_nominal = 30, False, True
        return modelo, votantes

    def formar(self, modelo, *votantes):
        for v in votantes:
            v.estado = "Esperando verificación"
            modelo.fila_verificacion.append(v)

    def llegar(self, modelo, *votantes):
        modelo.leer_reportes({"agents": [
            {"id": str(v.unique_id), "arrived": True, "pos": v.celda_destino} for v in votantes
        ]})

    def eventos(self, modelo, tipo):
        return [e for e in modelo.historial_unity if e.get("event") == tipo]

    def test_un_funcionario_por_mesa_y_separado_de_los_votantes(self):
        modelo, votantes = self.crear(5, num_verificadores=2)
        self.assertEqual([f.station_id for f in modelo.funcionarios], ["V1", "V2"])
        self.assertEqual([f.celda for f in modelo.funcionarios], modelo.mapa_celdas["verificadores"][:2])
        self.assertTrue(all(f.estado == "Libre" for f in modelo.funcionarios))
        self.assertEqual(len(modelo.agents), 7)
        self.assertEqual(len(modelo.agents_by_type[Funcionario]), 2)
        # Los votantes conservan los ids 1..N
        self.assertEqual([v.unique_id for v in votantes], [1, 2, 3, 4, 5])
        self.assertEqual(modelo.obtener_estadisticas()["total_votantes"], 5)
        self.assertEqual(len(ProcesoElectoralModel(num_votantes=0, rng=1).votantes), 0)

    def test_aceptacion_estados_y_comunicacion(self):
        modelo, (v, *_) = self.crear()
        f = modelo.funcionarios[0]
        self.formar(modelo, v)
        with patch.object(modelo.random, "randint", return_value=3):
            modelo.asignar_verificadores()
            self.assertEqual((f.estado, f.votante_actual), ("Llamando", v))
            self.assertEqual((v.estado, v.funcionario, v.celda_destino), ("Yendo a verificación", f, f.celda))
            self.assertFalse(self.eventos(modelo, "verification_started"))
            self.llegar(modelo, v)
            self.assertEqual((f.estado, v.estado), ("Revisando credencial", "Verificando"))
            inicio = self.eventos(modelo, "verification_started")
            self.assertEqual([(e["agent_id"], e["station_id"]) for e in inicio], [(str(v.unique_id), "V1")])
            for _ in range(3):
                modelo.step()
        self.assertEqual((f.estado, f.atendidos, f.rechazados), ("Libre", 1, 0))
        self.assertIsNone(f.votante_actual)
        self.assertIsNone(v.funcionario)
        self.assertIn(v.estado, ("Esperando mampara", "Yendo a mampara"))
        fin = self.eventos(modelo, "FinVerificacion")
        self.assertEqual([e["station_id"] for e in fin], ["V1"])

    def test_rechazo_por_lista_nominal(self):
        modelo, (v, siguiente, *_) = self.crear()
        f = modelo.funcionarios[0]
        v.en_lista_nominal = False
        self.formar(modelo, v, siguiente)
        with patch.object(modelo, "_elegir_recurso_menos_congestionado", return_value=0), \
                patch.object(modelo.random, "randint", return_value=2):
            # Solo dejamos libre la mesa V1 para ver que se queda ocupada durante el rechazo
            for otro in modelo.funcionarios[1:]:
                otro.estado = "Llamando"
            modelo.asignar_verificadores()
            self.llegar(modelo, v)
            modelo.step()
            modelo.step()
            self.assertEqual((f.estado, f.rechazados), ("Rechazando", 1))
            self.assertEqual((v.estado, v.celda_destino), ("Abandonó", modelo.mapa_celdas["entrada"]))
            self.assertEqual(list(modelo.fila_verificacion), [siguiente])
            modelo.step()
        self.assertEqual((f.estado, f.votante_actual), ("Llamando", siguiente))
        abandono = self.eventos(modelo, "abandoned")
        self.assertEqual(len(abandono), 1)
        self.assertEqual(abandono[0]["agent_id"], str(v.unique_id))
        self.assertEqual(abandono[0]["reason"], "not_on_list")
        self.assertEqual(abandono[0]["station_id"], "V1")
        # Forma del evento según el contrato: {"event", "agent_id", "reason", "t"}
        self.assertEqual(abandono[0]["event"], "abandoned")
        self.assertIsInstance(abandono[0]["t"], (int, float))
        self.assertFalse(self.eventos(modelo, "FinVerificacion"))
        self.assertEqual(modelo.obtener_estadisticas()["outcomes"]["abandoned"], 1)
        self.assertIsNone(v.voto)

    def test_reason_del_rechazo_es_not_on_list(self):
        modelo, (v, *_) = self.crear()
        v.en_lista_nominal = False
        self.formar(modelo, v)
        with patch.object(modelo, "_elegir_recurso_menos_congestionado", return_value=0), \
                patch.object(modelo.random, "randint", return_value=1):
            modelo.asignar_verificadores()
            self.llegar(modelo, v)
            modelo.step()
            modelo.step()
        (evento,) = self.eventos(modelo, "abandoned")
        self.assertEqual(
            {k: evento[k] for k in ("event", "agent_id", "reason")},
            {"event": "abandoned", "agent_id": str(v.unique_id), "reason": "not_on_list"},
        )
        self.assertIsInstance(evento["t"], (int, float))

    def agente_sync(self, modelo, v):
        respuesta = modelo.generar_respuesta_sync(unity=True)
        return next((a for a in respuesta["agents"] if a["id"] == str(v.unique_id)), None), respuesta

    def assertRegresaALaEntrada(self, modelo, v, reporte):
        entrada = modelo.mapa_celdas["entrada"]
        # Mismo paso del abandono: Unity lo ve caminando a la entrada, todavía vivo
        agente, respuesta = self.agente_sync(modelo, v)
        self.assertEqual((agente["state"], agente["command"]), ("abandoned", "move"))
        self.assertEqual([agente["target_x"], agente["target_y"]], entrada)
        self.assertNotIn(str(v.unique_id), respuesta["removed"])
        self.assertTrue(v.vivo)
        # Unity reporta que llegó a la entrada: sale en removed y deja de estar en agents
        modelo.leer_reportes({"agents": [{"id": str(v.unique_id), **reporte}]})
        agente, respuesta = self.agente_sync(modelo, v)
        self.assertIsNone(agente)
        self.assertIn(str(v.unique_id), respuesta["removed"])
        self.assertFalse(v.vivo)

    def test_llegada_camina_al_final_de_la_fila_antes_de_decidir(self):
        modelo, (v, *_) = self.crear()
        final_fila = modelo.mapa_celdas["fila_verificacion"][0]
        self.assertIsNone(self.agente_sync(modelo, v)[0])  # "En camino": Unity todavía no lo ve
        with patch.object(v, "decidir_formarse") as decidir:
            v.llegar()
            modelo._actualizar_navegacion_filas()
            # Entra al salón: Unity lo ve caminar al final de la fila y aún no decide
            agente, _ = self.agente_sync(modelo, v)
            self.assertEqual((agente["state"], agente["command"]), ("en_route", "move"))
            self.assertEqual([agente["target_x"], agente["target_y"]], final_fila)
            decidir.assert_not_called()
            self.assertFalse(self.eventos(modelo, "joined_queue") + self.eventos(modelo, "abandoned"))

    def test_llegada_se_forma_al_llegar_a_la_fila(self):
        modelo, (v, *_) = self.crear()
        v.llegar()
        with patch.object(v, "decidir_formarse", return_value="Formarse"), \
                patch.object(modelo, "asignar_verificadores"):
            self.llegar(modelo, v)
        self.assertEqual(v.estado, "Esperando verificación")
        self.assertEqual(list(modelo.fila_verificacion), [v])
        self.assertEqual(len(self.eventos(modelo, "joined_queue")), 1)

    def test_abandono_al_llegar_regresa_a_la_entrada(self):
        modelo, (v, *_) = self.crear()
        v.llegar()
        # Llega al final de la fila, ve la fila y decide irse: camina de regreso a la entrada
        with patch.object(v, "decidir_formarse", return_value="Abandonar"):
            self.llegar(modelo, v)
        self.assertEqual(v.pos, modelo.mapa_celdas["fila_verificacion"][0])
        self.assertEqual(len(self.eventos(modelo, "abandoned")), 1)
        modelo._actualizar_navegacion_filas()
        self.assertRegresaALaEntrada(modelo, v, {"arrived": True})

    def test_rechazo_regresa_a_la_entrada(self):
        modelo, (v, *_) = self.crear()
        v.en_lista_nominal = False
        self.formar(modelo, v)
        with patch.object(modelo, "_elegir_recurso_menos_congestionado", return_value=0), \
                patch.object(modelo.random, "randint", return_value=1):
            modelo.asignar_verificadores()
            # Unity confirma la mesa sin mandar pos: pos se queda en la entrada
            modelo.leer_reportes({"agents": [{"id": str(v.unique_id), "arrived": True}]})
            while v.estado != "Abandonó":
                modelo.step()
        self.assertRegresaALaEntrada(modelo, v, {"status": "arrived", "pos": modelo.mapa_celdas["entrada"]})

    def test_abandono_sin_confirmacion_sale_por_timeout(self):
        modelo, (v, *_) = self.crear()
        with patch.object(v, "decidir_formarse", return_value="Abandonar"):
            v.decidir_en_la_fila()
        for _ in range(modelo.arrival_timeout_steps - 1):
            modelo._actualizar_navegacion_filas()
            self.assertTrue(v.vivo)
        modelo.removed_ids.clear()
        modelo._actualizar_navegacion_filas()
        self.assertFalse(v.vivo)
        self.assertEqual(modelo.removed_ids, [str(v.unique_id)])

    def test_abandono_en_la_fila_no_lleva_reason(self):
        modelo, (v, *_) = self.crear()
        with patch.object(v, "decidir_formarse", return_value="Abandonar"):
            v.decidir_en_la_fila()
        self.assertNotIn("reason", self.eventos(modelo, "abandoned")[0])

    def test_r1_atencion_preferente(self):
        modelo, votantes = self.crear(5)
        f = modelo.funcionarios[0]
        self.formar(modelo, *votantes)
        self.assertEqual(f.elegir_votante(modelo.fila_verificacion), 0)
        votantes[2].prioridad = True
        self.assertEqual(f.elegir_votante(modelo.fila_verificacion), 2)
        votantes[2].prioridad = False
        votantes[3].prioridad = True  # Fuera de las primeras posiciones: respeta la fila
        self.assertEqual(f.elegir_votante(modelo.fila_verificacion), 0)
        votantes[1].prioridad = True
        f.llamar_siguiente()
        self.assertIs(f.votante_actual, votantes[1])
        self.assertEqual(list(modelo.fila_verificacion), [votantes[0], *votantes[2:]])

    def test_r2_duracion_segun_fila_y_edad(self):
        modelo, (v, *_) = self.crear()
        f = modelo.funcionarios[0]
        largo = electoral.UMBRAL_FILA_LARGA
        casos = ((4, 1, False, 4), (4, largo, False, 3), (4, 1, True, 5), (4, largo, True, 4), (2, largo, False, 1))
        for sorteo, fila, prioridad, esperado in casos:
            with self.subTest(sorteo=sorteo, fila=fila, prioridad=prioridad):
                v.prioridad = prioridad
                with patch.object(modelo.random, "randint", return_value=sorteo):
                    self.assertEqual(f.decidir_duracion(v, fila), esperado)

    def test_r5_terremoto_evacua_funcionarios(self):
        modelo, (v, w, *_) = self.crear()
        self.formar(modelo, v, w)
        modelo.asignar_verificadores()
        self.llegar(modelo, v)
        f = v.funcionario
        self.assertEqual(f.estado, "Revisando credencial")
        modelo.evento_terremoto()
        self.assertTrue(all(fun.estado == "Evacuando" for fun in modelo.funcionarios))
        self.assertIsNone(f.evento_pendiente)
        self.assertIsNone(v.funcionario)
        self.assertEqual(v.estado, "Evacuado")
        # Un evacuado ya no llama a nadie
        self.formar(modelo, w)
        modelo.asignar_verificadores()
        self.assertIsNone(f.votante_actual)
        for _ in range(15):
            modelo.step()
        self.assertEqual(f.atendidos + f.rechazados, 0)

    def test_probabilidad_configurable_y_flujo_independiente(self):
        semillas = {}
        for probabilidad in (0.0, 0.5, 1.0):
            with patch.object(electoral, "PROBABILIDAD_NO_EN_LISTA", probabilidad):
                modelo = ProcesoElectoralModel(num_votantes=40, rng=5)
            en_lista = [v.en_lista_nominal for v in modelo.votantes]
            if probabilidad == 0.0:
                self.assertTrue(all(en_lista))
            elif probabilidad == 1.0:
                self.assertFalse(any(en_lista))
            else:
                self.assertTrue(0 < sum(en_lista) < 40)
            # Cambiar la probabilidad no mueve las edades ni las personalidades
            semillas[probabilidad] = [(v.edad, v.personalidad) for v in modelo.votantes]
        self.assertEqual(semillas[0.0], semillas[0.5])
        self.assertEqual(semillas[0.0], semillas[1.0])

    def test_datacollector_por_tipo(self):
        modelo, _ = self.crear()
        modelo.step()
        funcionarios = modelo.datacollector.get_agenttype_vars_dataframe(Funcionario)
        votantes = modelo.datacollector.get_agenttype_vars_dataframe(Votante)
        self.assertEqual(len(funcionarios), 3)
        self.assertEqual(set(funcionarios.columns) & {"Atendidos", "Rechazados"}, {"Atendidos", "Rechazados"})
        self.assertEqual(len(votantes), 4)
        self.assertIn("RechazadosListaNominal", modelo.datacollector.get_model_vars_dataframe())

    def test_flask_jornada_con_rechazos_sin_funcionarios_en_unity(self):
        self.enterContext(patch.object(servidor, "modelo_actual", None))
        self.enterContext(patch.object(electoral, "PROBABILIDAD_NO_EN_LISTA", 0.5))
        cliente = servidor.app.test_client()
        carga = {"api_version": "1.1", "seed": 7, "num_voters": 12, "earthquake_mode": "off"}
        respuesta = cliente.post("/init", json=carga).json
        modelo = servidor.modelo_actual
        ids_funcionarios = {str(f.unique_id) for f in modelo.funcionarios}
        ids_votantes = {str(v.unique_id) for v in modelo.votantes}
        vistos, rechazos = set(), []
        for ack in range(200):
            if respuesta["done"]:
                break
            reportes = [{"id": a["id"], "arrived": True, "pos": [a["target_x"], a["target_y"]]}
                        for a in respuesta["agents"] if a["command"] == "move"]
            # Unity no puede mover a un funcionario aunque mande su id
            reportes += [{"id": i, "arrived": True} for i in ids_funcionarios]
            respuesta = cliente.post("/sync", json={"api_version": "1.1", "ack_step": ack, "agents": reportes}).json
            vistos |= {a["id"] for a in respuesta["agents"]} | set(respuesta["removed"])
            rechazos += [e for e in respuesta["events"] if e["event"] == "abandoned" and "reason" in e]
            agentes = cliente.get("/get_agents").json["agents"]
            self.assertTrue(ids_funcionarios.isdisjoint(a["id"] for a in agentes))
        self.assertTrue(respuesta["done"])
        self.assertTrue(vistos <= ids_votantes)
        self.assertTrue(rechazos)
        self.assertTrue(all(e["reason"] == "not_on_list" for e in rechazos))
        self.assertTrue(all(e["station_id"] in ("V1", "V2", "V3") for e in rechazos))
        rechazados = sum(f.rechazados for f in modelo.funcionarios)
        self.assertEqual(rechazados, len(rechazos))
        stats = respuesta["stats"]
        self.assertEqual(stats["total_votantes"], 12)
        self.assertEqual(stats["finalizados"], respuesta["tally"]["deposited"])
        self.assertEqual(stats["finalizados"], sum(f.atendidos for f in modelo.funcionarios))


if __name__ == "__main__":
    unittest.main()
