"""Casilla 0024 B1, distrito federal 01 de Jalisco, Presidencia 2024.

Los conteos por candidatura se publican con los identificadores de Unity.
El desglose del INE y el comando de calibración están en calibracion_electoral.md.
"""

DATOS_INE = {
    "seccion": 24,
    "casilla": "B1",
    "lista_nominal": 596,
    "votos_por_partido": {"Candidato A": 113, "Candidato B": 105, "Candidato C": 202},
    "votos_nulos": 5,
    "candidatos_no_registrados": 0,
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
