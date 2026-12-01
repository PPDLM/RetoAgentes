import io
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import app as servidor


class ErroresSyncTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, BALLOT_THEFT_MODE="off"))
        self.enterContext(patch.object(servidor, "modelo_actual", None))
        self.cliente = servidor.app.test_client()

    def assertError(self, respuesta, status, code):
        self.assertEqual(respuesta.status_code, status)
        self.assertEqual(respuesta.json["code"], code)
        self.assertIsInstance(respuesta.json["error"], str)

    def test_sin_init_y_servidor_reiniciado(self):
        # Nunca se llamó /init: es una petición mal formada
        for carga in ({}, {"ack_step": 0}, {"api_version": "1.1", "ack_step": 0}):
            with self.subTest(carga=carga):
                self.assertError(self.cliente.post("/sync", json=carga), 400, "bad_request")
        self.assertError(self.cliente.post("/sync"), 400, "bad_request")
        self.assertError(self.cliente.get("/get_agents"), 400, "bad_request")
        # Unity ya iba en un paso > 0: el servidor se reinició y debe pedirle /init de nuevo
        reinicio = self.cliente.post("/sync", json={"api_version": "1.1", "ack_step": 7})
        self.assertError(reinicio, 409, "step_mismatch")
        self.assertEqual((reinicio.json["expected_step"], reinicio.json["received_ack_step"]), (0, 7))
        self.assertIsNone(servidor.modelo_actual)

    def test_ack_step_invalido(self):
        for modelo_cargado in (False, True):
            if modelo_cargado:
                self.assertEqual(self.cliente.post("/init", json={"seed": 5, "num_voters": 3}).status_code, 200)
            for ack in ("3", 1.5, -1, True, None, [1]):
                with self.subTest(modelo_cargado=modelo_cargado, ack=ack):
                    self.assertError(self.cliente.post("/sync", json={"ack_step": ack}), 400, "bad_request")
            self.assertError(self.cliente.post("/sync", json=[1, 2]), 400, "bad_request")
        # Un error no avanza el modelo y el flujo normal sigue funcionando después
        self.assertEqual(servidor.modelo_actual.current_step, 0)
        self.assertEqual(self.cliente.post("/sync", json={"ack_step": 0}).json["step"], 1)
        # Con modelo, el caso B (Unity adelantado) sigue respondiendo 409
        self.assertError(self.cliente.post("/sync", json={"ack_step": 9}), 409, "step_mismatch")


if __name__ == "__main__":
    unittest.main()
