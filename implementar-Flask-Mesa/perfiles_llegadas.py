"""perfiles_llegadas.py — parámetros de la parte de José (llegadas, clima, autobús, filas).

Valores tomados de la investigación "Fundamento Estadístico, Operativo y
Multiagente para Ballot Voting Simulator". Entre paréntesis va el nivel de
evidencia: 1 dato empírico, 2 estimación con datos, 3 extrapolación de otro
contexto, 4 hipótesis de simulación, 5 parámetro pedagógico (solo demo).

Se elige con la variable de entorno VOTING_PROFILE (realistic | stress | demo).
Por defecto es "demo", porque Unity corre 1.5 s por minuto: 600 ticks serían
15 min reales y 60 ticks son 1.5 min (más el tiempo de vaciar la fila).

N no sale de aquí: es el num_voters que manda Unity en /init (por defecto 425, los
emitidos de la casilla 0024 B1; ver config_casilla.py y calibracion_electoral.md).
El "N" de cada perfil es solo para los experimentos por lotes (batch_run).
"""

ESTADOS_CLIMA = ["clear", "light_rain", "heavy_rain", "storm"]

# Minutos de servicio (randint min, max) que usan el Funcionario (verificación) y el modelo
# (mampara y urna). Son los valores originales del .py; un perfil puede reemplazarlos con
# "tiempos_servicio".
TIEMPOS_SERVICIO_BASE = {"verificacion": (2, 7), "mampara": (3, 9), "urna": (1, 3)}

PERFILES_LLEGADAS = {
    # ------------------------------------------------------------------ realista
    "realistic": {
        "N_experimentos": 425,                     # votaron en la casilla 0024 B1, Jalisco 2024 (1)
        "T": 600,                                  # 8:00–18:00, LGIPE art. 285 (1)
        # Calibrado para que la casilla 0024 B1 atienda a sus 425 votantes en las 10 h (0.71/min)
        # con 3 mesas, 2 mamparas y 1 urna. Con los tiempos base (2–7, 3–9, 1–3) la mampara solo
        # atiende ~20 por hora y la jornada se alarga a ~19.5 h. No hay medición directa de estos
        # tiempos: salen de ajustar la capacidad al resultado oficial de la casilla (2).
        "tiempos_servicio": {"verificacion": (1, 3), "mampara": (1, 3), "urna": (1, 1)},
        "pesos_horarios": [0.85, 1.40, 1.40, 1.15, 1.15,
                           0.70, 0.70, 1.05, 1.05, 0.75],   # perfil bimodal (3)
        # DTMC por minuto, filas = estado actual, columnas = siguiente (3–4)
        "matriz_clima": [
            [0.9989, 0.0011, 0.0,   0.0],
            [0.04,   0.94,   0.02,  0.0],
            [0.0,    0.05,   0.935, 0.015],
            [0.0,    0.0,    0.07,  0.93],
        ],
        "ciclo_vespertino": True,                  # P(clear→light) ×0.5 mañana, ×1.5 tarde
        "multiplicador_clima": {"clear": 1.00, "light_rain": 0.90,
                                "heavy_rain": 0.50, "storm": 0.15},   # (4, calibrado a 3)
        "rebote": 0.85,                            # suprimidos que solo se retrasan (4)
        "drenaje": {"clear": 0.08, "light_rain": 0.03,
                    "heavy_rain": 0.0, "storm": 0.0},                 # min^-1 (4)
        "bus_prob_jornada": 0.30, "bus_max": 2, "bus_cooldown": 120,  # (4)
        "bus_n": 40, "bus_p": 0.35, "bus_min": 5, "bus_max_tam": 25,  # media 14 (4)
        "bus_ventana": (0.10, 0.80),
        "paciencia_k": 2.2, "paciencia_escala": 42.0,                 # Weibull, min (4)
        "paciencia_clip": (8.0, 90.0), "peso_estancado": 1.5,
        "balk_L_min": 5, "balk_L50": 25, "balk_k": 0.22,              # (4, anclado a 3)
        "motivacion": (0.80, 1.20),
        "edad_prioridad": 60,                      # Ley Adultos Mayores art. 3 (1)
        "fraccion_prioritaria": 0.2265,            # votantes 60+ en Jalisco 2024 (1)
        "ceder_beta": (4.5, 1.5),                  # empatía, media 0.75 (4)
        "ceder_pena_espera": 0.01, "ceder_pena_frente": 0.005,
        "ceder_clip": (0.25, 0.95),
    },
    # ------------------------------------------------------------------ estrés
    "stress": {
        "N_experimentos": 560, "T": 600,
        "pesos_horarios": [0.90, 1.65, 1.65, 1.10, 1.00,
                           0.55, 0.55, 1.15, 1.15, 0.30],
        "matriz_clima": [
            [0.994, 0.005, 0.001, 0.0],
            [0.02,  0.94,  0.04,  0.0],
            [0.0,   0.03,  0.935, 0.035],
            [0.0,   0.0,   0.045, 0.955],
        ],
        "ciclo_vespertino": False,
        "multiplicador_clima": {"clear": 1.00, "light_rain": 0.85,
                                "heavy_rain": 0.45, "storm": 0.10},
        "rebote": 0.80,
        "drenaje": {"clear": 0.12, "light_rain": 0.03, "heavy_rain": 0.0, "storm": 0.0},
        "bus_prob_jornada": 0.90, "bus_max": 4, "bus_cooldown": 60,
        "bus_n": 45, "bus_p": 0.50, "bus_min": 12, "bus_max_tam": 35,
        "bus_ventana": (0.10, 0.80),
        "paciencia_k": 2.0, "paciencia_escala": 30.0,
        "paciencia_clip": (8.0, 90.0), "peso_estancado": 1.8,
        "balk_L_min": 4, "balk_L50": 18, "balk_k": 0.25,
        "motivacion": (0.80, 1.20),
        "edad_prioridad": 60, "fraccion_prioritaria": 0.25,
        "ceder_beta": (3.0, 2.0),
        "ceder_pena_espera": 0.01, "ceder_pena_frente": 0.005,
        "ceder_clip": (0.25, 0.95),
    },
    # ------------------------------------------------------------------ demo (5)
    # Solo para mostrar lluvia, rebote, autobús, cesiones y abandonos en pocos
    # minutos. No presentar estos números como estadísticas reales.
    "demo": {
        "N_experimentos": 120, "T": 60,                  # ~1.5 min en Unity (1.5 s por minuto)
        "pesos_horarios": [0.85, 1.40, 1.40, 1.15, 1.15,
                           0.70, 0.70, 1.05, 1.05, 0.75],
        "matriz_clima": [
            [0.96, 0.035, 0.005, 0.0],
            [0.08, 0.84,  0.08,  0.0],
            [0.0,  0.10,  0.80,  0.10],
            [0.0,  0.0,   0.15,  0.85],
        ],
        "ciclo_vespertino": False,
        "multiplicador_clima": {"clear": 1.00, "light_rain": 0.85,
                                "heavy_rain": 0.50, "storm": 0.15},
        "rebote": 0.85,
        "drenaje": {"clear": 0.15, "light_rain": 0.03, "heavy_rain": 0.0, "storm": 0.0},
        "bus_prob_jornada": 0.99, "bus_max": 2, "bus_cooldown": 30,
        "bus_n": 25, "bus_p": 0.48, "bus_min": 8, "bus_max_tam": 18,
        "bus_ventana": (0.10, 0.80),
        "paciencia_k": 2.2, "paciencia_escala": 16.0,
        "paciencia_clip": (4.0, 90.0), "peso_estancado": 1.6,
        "balk_L_min": 3, "balk_L50": 12, "balk_k": 0.30,
        "motivacion": (0.80, 1.20),
        "edad_prioridad": 60, "fraccion_prioritaria": 0.30,
        "ceder_beta": (3.5, 1.5),
        "ceder_pena_espera": 0.01, "ceder_pena_frente": 0.005,
        "ceder_clip": (0.25, 0.95),
    },
}
