from math import isclose, isfinite
from random import Random


# Sección 0024 B1. Pesos calculados en el orden de PERSONALITY_PREFERENCES.
PERSONALITY_WEIGHTS = (
    0.47092901987777136,
    0.2544219176939282,
    0.11243038608347425,
    0.16221867634482623,
)
PERSONALITY_PREFERENCES = (
    (0.10, 0.15, 0.75),
    (0.35, 0.30, 0.35),
    (0.10, 0.70, 0.20),
    (0.75, 0.15, 0.10),
)
NULL_VOTE_PROBABILITY = 5 / 425
VOTO_NULO = "Voto Nulo"


def validar_configuracion(candidatos: list[str]) -> None:
    if len(candidatos) != 3 or len(set(candidatos)) != 3 or VOTO_NULO in candidatos:
        raise ValueError("Las personalidades requieren tres candidaturas distintas, sin incluir el voto nulo.")
    distribuciones = (PERSONALITY_WEIGHTS, *PERSONALITY_PREFERENCES)
    if len(PERSONALITY_PREFERENCES) != 4 or tuple(map(len, distribuciones)) != (4, 3, 3, 3, 3):
        raise ValueError("Se requieren cuatro perfiles con tres preferencias cada uno.")
    if any(
        any(not isfinite(p) or p < 0 for p in distribucion)
        or not isclose(sum(distribucion), 1, rel_tol=0, abs_tol=1e-8)
        for distribucion in distribuciones
    ) or not 0 <= NULL_VOTE_PROBABILITY <= 1:
        raise ValueError("Las distribuciones deben sumar 1 y tener probabilidades válidas.")


def asignar_personalidad(rng: Random) -> int:
    return rng.choices(range(4), weights=PERSONALITY_WEIGHTS)[0]


def seleccionar_voto(rng: Random, personalidad: int, candidatos: list[str]) -> str:
    # Primero vemos si el voto es nulo y si no elige con las probabilidades de su perfil
    if rng.random() < NULL_VOTE_PROBABILITY:
        return VOTO_NULO
    return rng.choices(candidatos, weights=PERSONALITY_PREFERENCES[personalidad])[0]
