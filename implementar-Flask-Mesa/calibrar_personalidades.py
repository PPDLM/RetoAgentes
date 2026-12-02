import argparse
import json
from itertools import combinations

import numpy as np

from personalidades import PERSONALITY_PREFERENCES, validar_configuracion


def calibrar(votos: list[int], nulos: int, no_registrados: int = 0, minimo: float = 0.01) -> dict:
    if len(votos) != 3 or any(type(n) is not int or n < 0 for n in (*votos, nulos, no_registrados)):
        raise ValueError("Usa tres conteos enteros no negativos, más nulos y no registrados.")
    if not sum(votos) or not 0 <= minimo <= 0.25:
        raise ValueError("Se requieren votos para las candidaturas y un mínimo entre 0 y 0.25.")
    validar_configuracion(["A", "B", "C"])
    preferencias = np.asarray(PERSONALITY_PREFERENCES)
    objetivo = np.asarray(votos) / sum(votos)
    uniforme = np.full(4, 0.25)
    # El conjunto alcanzable es el casco convexo de cuatro vértices en el plano de probabilidades.
    vertices = minimo * preferencias.sum(axis=0) + (1 - 4 * minimo) * preferencias
    matriz = np.vstack((np.ones(4), preferencias.T))

    def pesos_para(meta):
        candidatos = []
        for cantidad_libre in range(1, 5):
            for libres in combinations(range(4), cantidad_libre):
                indices = list(libres)
                pesos = np.full(4, minimo, dtype=float)
                pesos[indices] = uniforme[indices]
                ajuste, *_ = np.linalg.lstsq(matriz[:, indices], np.r_[1, meta] - matriz @ pesos, rcond=None)
                pesos[indices] += ajuste
                if np.min(pesos) >= minimo - 1e-10 and np.allclose(matriz @ pesos, np.r_[1, meta], atol=1e-10, rtol=0):
                    candidatos.append(pesos)
        return min(candidatos, key=lambda w: np.linalg.norm(w - uniforme), default=None)

    pesos = pesos_para(objetivo)
    exacta = pesos is not None
    if not exacta:
        proyecciones = list(vertices)
        for a, b in combinations(vertices, 2):
            direccion = b - a
            longitud = direccion @ direccion
            if longitud:
                fraccion = np.clip((objetivo - a) @ direccion / longitud, 0, 1)
                proyecciones.append(a + fraccion * direccion)
        meta = min(proyecciones, key=lambda p: np.linalg.norm(p - objetivo))
        pesos = pesos_para(meta)
        if pesos is None:
            raise ArithmeticError("No se pudo comprobar una solución dentro de la tolerancia numérica.")

    pesos = np.maximum(pesos, minimo)
    pesos[np.argmax(pesos)] += 1 - pesos.sum()
    estimada = pesos @ preferencias
    return {
        "exacta": exacta,
        "minimo": minimo,
        "pesos": pesos.tolist(),
        "objetivo": objetivo.tolist(),
        "estimada": estimada.tolist(),
        "residual": (estimada - objetivo).tolist(),
        "norma_residual": float(np.linalg.norm(estimada - objetivo)),
        "probabilidad_nulo": nulos / (sum(votos) + nulos + no_registrados),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Calibra cuatro perfiles con tres candidaturas (en el orden del modelo).")
    for nombre in ("A", "B", "C", "nulos"):
        parser.add_argument(nombre, type=int)
    parser.add_argument("--no-registrados", type=int, default=0)
    parser.add_argument("--minimo", type=float, default=0.01)
    args = parser.parse_args()
    try:
        resultado = calibrar([args.A, args.B, args.C], args.nulos, args.no_registrados, args.minimo)
        if not resultado["exacta"]:
            sin_minimo = calibrar([args.A, args.B, args.C], args.nulos, args.no_registrados, 0)
            resultado["diagnostico"] = (
                "No hay solución exacta con este mínimo. Reducir el mínimo puede permitirla."
                if sin_minimo["exacta"] else "No hay solución exacta incluso con mínimo cero. Modifica las preferencias o acepta el residual."
            )
        print(json.dumps(resultado, indent=2, ensure_ascii=False))
    except ValueError as error:
        parser.error(str(error))
