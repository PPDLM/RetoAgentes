"""Parámetros de la casilla simulada, todos en un solo lugar.

PENDIENTE: llenar DATOS_INE con el resultado oficial de la casilla (cómputo del INE / acta de escrutinio).
Mientras estén en None el modelo usa los valores de respaldo de abajo.

Ojo: las personalidades (personalidades.py) están calibradas con los totales estatales de Jalisco,
no con una casilla. Si se llenan los votos por partido, hay que volver a correr
    python calibrar_personalidades.py <votos 1> <votos 2> <votos 3> <nulos> --no-registrados <n>
en el MISMO orden que "votos_por_partido" y copiar los pesos a PERSONALITY_WEIGHTS.
"""

DATOS_INE = {
    "seccion": None,                    # ej. 1234
    "casilla": None,                    # ej. "B1" (básica), "C1" (contigua)
    "lista_nominal": None,              # Ciudadanos registrados en la lista nominal de esa casilla
    "votos_por_partido": None,          # ej. {"Partido 1": 120, "Partido 2": 80, "Partido 3": 150}; exactamente 3
    "votos_nulos": None,
    "candidatos_no_registrados": None,  # Votos por candidaturas no registradas (no son personas fuera de la lista)
}

# Valores de respaldo mientras no haya datos de la casilla
NUM_VOTANTES_RESPALDO = 15
CANDIDATOS_RESPALDO = ["Candidato A", "Candidato B", "Candidato C"]

# SUPUESTO (no hay dato oficial): probabilidad de que quien llega no esté en la lista nominal de esa casilla.
# En casillas básicas y contiguas solo vota quien aparece en su lista nominal. El INE no publica cuántas
# personas se rechazan por casilla; los casos típicos son llegar a la casilla equivocada, no haber actualizado
# el domicilio o traer una credencial no vigente. Usamos 2% (1 de cada 50) como valor bajo y razonable para la
# demostración; los tests muestran que cambiarlo no altera los demás sorteos de una corrida con semilla.
PROBABILIDAD_NO_EN_LISTA = 0.02


def votos_totales(datos: dict = DATOS_INE) -> int | None:
    """Votos depositados = votos por partido + nulos + candidatos no registrados."""
    if datos["votos_por_partido"] is None:
        return None
    return sum(datos["votos_por_partido"].values()) + (datos["votos_nulos"] or 0) + (datos["candidatos_no_registrados"] or 0)


def participacion(datos: dict = DATOS_INE) -> float | None:
    """Porcentaje de participación = votos totales / lista nominal * 100."""
    total = votos_totales(datos)
    if total is None or not datos["lista_nominal"]:
        return None
    return round(total / datos["lista_nominal"] * 100, 2)


# N = votantes que asistieron. El INE solo registra a quien votó, así que los votos totales son una cota
# inferior: en la simulación algunos de esos N abandonan la fila o no están en la lista nominal.
NUM_VOTANTES = votos_totales() or NUM_VOTANTES_RESPALDO
CANDIDATOS = list(DATOS_INE["votos_por_partido"] or CANDIDATOS_RESPALDO)
