import io
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import config_casilla
from proceso_electoral_mflask import ProcesoElectoralModel


class ConfigCasillaTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, BALLOT_THEFT_MODE="off"))

    def test_respaldo_sin_datos(self):
        sin_datos = {"votos_por_partido": None, "lista_nominal": None}
        self.assertIsNone(config_casilla.votos_totales(sin_datos))
        self.assertIsNone(config_casilla.participacion(sin_datos))

    def test_casilla_0024_b1(self):
        self.assertEqual(config_casilla.votos_totales(), 425)
        self.assertEqual(config_casilla.NUM_VOTANTES, 425)
        self.assertEqual(config_casilla.participacion(), 71.31)
        modelo = ProcesoElectoralModel(num_votantes=1, rng=1)
        self.assertEqual(modelo.candidatos, ["Candidato A", "Candidato B", "Candidato C"])
        self.assertEqual([config_casilla.DATOS_INE["votos_por_partido"][c] for c in modelo.candidatos], [113, 105, 202])

    def test_datos_de_ejemplo_y_partidos_reales(self):
        # Números inventados solo para probar las fórmulas
        datos = {
            "seccion": 1, "casilla": "B1", "lista_nominal": 600,
            "votos_por_partido": {"Partido 1": 120, "Partido 2": 80, "Partido 3": 150},
            "votos_nulos": 8, "candidatos_no_registrados": 2,
        }
        self.assertEqual(config_casilla.votos_totales(datos), 360)
        self.assertEqual(config_casilla.participacion(datos), 60.0)
        nombres = list(datos["votos_por_partido"])
        modelo = ProcesoElectoralModel(num_votantes=1, rng=1, candidatos=nombres)
        self.assertEqual(list(modelo.obtener_tally()["by_candidate"]), nombres)


if __name__ == "__main__":
    unittest.main()
