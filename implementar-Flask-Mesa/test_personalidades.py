import io
import os
import unittest
from contextlib import redirect_stdout
from random import Random
from unittest.mock import patch

import app as servidor
import config_casilla
import personalidades
from calibrar_personalidades import calibrar
import llegadas
from proceso_electoral_mflask import ProcesoElectoralModel


class PersonalidadesTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, BALLOT_THEFT_MODE="off"))

    def test_configuracion_y_calibracion(self):
        candidatos = ["A", "B", "C"]
        personalidades.validar_configuracion(candidatos)
        self.assertEqual(len(personalidades.PERSONALITY_PREFERENCES), 4)
        with patch.object(personalidades, "PERSONALITY_WEIGHTS", (1, 1, 0, 0)):
            with self.assertRaises(ValueError):
                personalidades.validar_configuracion(candidatos)
        with self.assertRaises(ValueError):
            personalidades.validar_configuracion(["A", "A", "C"])
        votos_jalisco = [1357385, 657745, 1688243]
        resultado = calibrar(votos_jalisco, 91785, 3098)
        self.assertTrue(resultado["exacta"])
        self.assertAlmostEqual(resultado["probabilidad_nulo"], 91785 / 3798256)
        imposible = calibrar(votos_jalisco, 91785, 3098, 0.05)
        self.assertFalse(imposible["exacta"])
        self.assertGreater(imposible["norma_residual"], 0)
        self.assertTrue(calibrar(votos_jalisco, 91785, 3098, 0)["exacta"])
        self.assertFalse(calibrar([1, 0, 0], 0, minimo=0)["exacta"])
        with self.assertRaises(ValueError):
            calibrar([-1, 2, 3], 0)

    def test_calibracion_activa(self):
        datos = config_casilla.DATOS_INE
        votos = [datos["votos_por_partido"][c] for c in config_casilla.CANDIDATOS]
        resultado = calibrar(votos, datos["votos_nulos"], datos["candidatos_no_registrados"])
        self.assertTrue(resultado["exacta"])
        self.assertAlmostEqual(personalidades.NULL_VOTE_PROBABILITY, resultado["probabilidad_nulo"])
        self.assertGreaterEqual(min(personalidades.PERSONALITY_WEIGHTS), 0.01)
        for esperado, calculado in zip(personalidades.PERSONALITY_WEIGHTS, resultado["pesos"], strict=True):
            self.assertAlmostEqual(esperado, calculado, places=12)

    def test_sorteos_ponderados_nulos_y_candidatos_reales(self):
        rng = Random(14)
        perfiles = [personalidades.asignar_personalidad(rng) for _ in range(1000)]
        self.assertEqual(set(perfiles), {0, 1, 2, 3})
        candidatos = ["Uno", "Dos", "Tres"]
        with patch.object(personalidades, "NULL_VOTE_PROBABILITY", 1):
            for perfil in range(4):
                self.assertEqual(personalidades.seleccionar_voto(rng, perfil, candidatos), "Voto Nulo")
        for perfil, pesos in enumerate(personalidades.PERSONALITY_PREFERENCES):
            with patch.object(personalidades, "NULL_VOTE_PROBABILITY", 0):
                muestra = [personalidades.seleccionar_voto(rng, perfil, candidatos) for _ in range(4000)]
            self.assertEqual(set(muestra), set(candidatos))
            for candidato, p in zip(candidatos, pesos, strict=True):
                self.assertAlmostEqual(muestra.count(candidato) / len(muestra), p, delta=0.035)

    def test_decision_persistente_y_deposito_unico(self):
        modelo = ProcesoElectoralModel(num_votantes=3, rng=23)
        votante, abandono, evacuacion = list(modelo.votantes)
        llegadas.sacar_de_llegadas(modelo, votante, abandono, evacuacion)  # se mueven a mano
        perfil = votante.personalidad
        estado_azar_jornada = modelo.random.getstate()
        votante.elegir_candidato()
        voto = votante.voto
        estado_azar_electoral = modelo.random_electoral.getstate()
        votante.elegir_candidato()
        self.assertEqual((votante.personalidad, votante.voto), (perfil, voto))
        self.assertEqual(modelo.random.getstate(), estado_azar_jornada)
        self.assertEqual(modelo.random_electoral.getstate(), estado_azar_electoral)
        votante.finalizar_casilla()
        self.assertEqual(modelo.obtener_tally()["deposited"], 0)
        with patch.object(abandono, "decidir_formarse", return_value="Abandonar"):
            abandono.llegar()
        self.assertEqual(abandono.estado, "Abandonó")
        self.assertIsNone(abandono.voto)
        for v in (votante, evacuacion):
            v.estado = "En casilla"
            v.recurso_asignado = 0
            v.elegir_candidato()
        votante.finalizar_casilla()
        modelo._intentar_robo_boletas()
        votante.finalizar_casilla()
        self.assertEqual(modelo.votos_robados, 1)
        self.assertEqual(modelo.obtener_tally()["deposited"], 0)
        self.assertEqual(modelo.obtener_estadisticas()["outcomes"]["finished"], 1)
        previa = (evacuacion.personalidad, evacuacion.voto)
        modelo.evento_terremoto()
        self.assertEqual(evacuacion.estado, "Evacuado")
        evacuacion.finalizar_casilla()
        self.assertEqual((evacuacion.personalidad, evacuacion.voto), previa)
        self.assertEqual(modelo.obtener_tally()["deposited"], 0)

    def test_privacidad_semilla_y_reinicio_en_flask(self):
        self.enterContext(patch.object(servidor, "modelo_actual", None))
        cliente = servidor.app.test_client()
        ocultos = {"personalidad", "voto", "Voto", "preferencias", "by_candidate"}

        def comprobar_privacidad(datos):
            if isinstance(datos, dict):
                self.assertTrue(ocultos.isdisjoint(datos))
                for valor in datos.values():
                    comprobar_privacidad(valor)
            elif isinstance(datos, list):
                for valor in datos:
                    comprobar_privacidad(valor)

        perfiles_originales = None
        for semilla in (13, 13, 14):
            inicio = cliente.post("/init", json={"seed": semilla, "num_voters": 20})
            self.assertEqual(inicio.status_code, 200)
            comprobar_privacidad(inicio.json)
            agentes = list(servidor.modelo_actual.votantes)
            self.assertTrue(all(v.voto is None for v in agentes))
            perfiles = [v.personalidad for v in agentes]
            if perfiles_originales is None:
                perfiles_originales = perfiles
            elif semilla == 13:
                self.assertEqual(perfiles, perfiles_originales)
            else:
                self.assertNotEqual(perfiles, perfiles_originales)
            sync = cliente.post("/sync", json={"ack_step": 0}).json
            comprobar_privacidad(sync)
            self.assertEqual(sync, cliente.post("/sync", json={"ack_step": 0}).json)
            comprobar_privacidad(cliente.get("/get_agents").json)
            self.assertEqual([v.personalidad for v in agentes], perfiles)
