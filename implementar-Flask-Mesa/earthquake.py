"""Terremoto, evacuación y revisión después del sismo (parte de Max).

Funciona con el modelo de proceso_electoral_mflask.py tal como está (estados en español, vivo,
removed_ids, schedule_event de Mesa). Lo único que cambia es el formato de los eventos que manda: salen
como dice el contrato de Unity (docs/API_CONTRACT.md del repo de Unity), porque Unity solo lee los eventos
que traen la llave "event":

    {"event": "external_event", "type": "earthquake", "t": 19.0}
    {"event": "evacuated", "agent_id": "4", "from_state": "in_booth", "t": 19.0}
    {"event": "inspection", "minutes": 15, "result": "resumed", "t": 34.0}

Con eso Unity hace la sacudida, las luces, el letrero rojo, la consola y el aviso de la revisión. La
evacuación en sí la sigue por el state de cada votante ("Evacuado" -> evacuated), que ya manda el modelo.

En proceso_electoral_mflask.py solo hay tres líneas que llaman a este archivo (ver README).
"""
from mesa.time import Priority

QUAKE_MIN, QUAKE_MAX = 10, 25        # randint(10, 25) del .py
QUAKE_PROBABILITY = 0.5              # earthquake_mode "probability"

INSPECCION_MIN, INSPECCION_MAX = 10, 20   # minutos que el presidente de casilla revisa el salón
P_REANUDAR = 0.7                          # probabilidad de que sea seguro seguir
P_REGRESO = 0.6                           # probabilidad de que un evacuado regrese a votar

# Estado del modelo -> estado del contrato, para from_state. Quien ya tenía su estación asignada
# ("Yendo a ...") cuenta como si ya estuviera en ella, igual que en el Mesa simulado de Unity.
ESTADO_CONTRATO = {
    "Esperando verificación": "waiting_verification",
    "Yendo a verificación": "verifying",
    "Verificando": "verifying",
    "Esperando mampara": "waiting_booth",
    "Yendo a mampara": "in_booth",
    "En mampara": "in_booth",
    "Esperando casilla": "in_booth",      # el .py no cambia el estado mientras espera la urna
    "Yendo a casilla": "at_ballot_box",
    "En casilla": "at_ballot_box",
}
FUERA_DEL_SALON = {"En camino", "Finalizado", "Abandonó", "Evacuado"}


def leer_earthquake_mode():
    """earthquake_mode del body de /init, sin tocar app.py. Fuera de Flask (pruebas): "always"."""
    try:
        from flask import has_request_context, request
    except ImportError:
        return "always"
    if has_request_context():
        return (request.get_json(silent=True) or {}).get("earthquake_mode", "always")
    return "always"


def elegir_minuto(rng, mode="always"):
    """Minuto del terremoto, o None si en esta corrida no hay."""
    if mode == "off":
        return None
    if mode == "probability" and rng.random() >= QUAKE_PROBABILITY:
        return None
    return rng.randint(QUAKE_MIN, QUAKE_MAX)


def programar(model, mode=None):
    """Va en el __init__ del modelo, en lugar de agendar el terremoto a mano."""
    model.quake_step = elegir_minuto(model.random, mode or leer_earthquake_mode())
    model.evacuados = []
    if model.quake_step is not None:
        # LOW como lo tenía Rodo: en el mismo minuto, primero las llegadas y luego el sismo.
        model.schedule_event(model.evento_terremoto, at=model.quake_step, priority=Priority.LOW)


def _emitir(model, evento, texto):
    print(f"[Min {model.time:4.0f}] {texto}")
    model.eventos_minuto.append(evento)
    model.historial_unity.append(evento)


def terremoto(model):
    t = float(model.time)
    _emitir(model, {"event": "external_event", "type": "earthquake", "t": t},
            "ALERTA: TERREMOTO - La casilla se evacúa y la votación se detiene")

    en_sitio = sorted((v for v in model.agents if v.vivo and v.estado not in FUERA_DEL_SALON),
                      key=lambda v: v.unique_id)
    for v in en_sitio:
        anterior = v.estado
        _emitir(model, {"event": "evacuated", "agent_id": str(v.unique_id),
                        "from_state": ESTADO_CONTRATO.get(anterior, "waiting_verification"), "t": t},
                f"Votante {v.unique_id:02d} evacuado (Estaba: {anterior})")
        v.estado = "Evacuado"
        v.salida = model.time
        v.recurso_asignado = None          # si estaba en la urna, su voto no se cuenta
        v.mover_a(model.mapa_celdas["salida"])
    model.evacuados = list(en_sitio)

    # Se cancela todo lo pendiente; los que venían en camino nunca entran.
    for v in model.agents:
        if v.evento_pendiente is not None:
            v.evento_pendiente.cancel()
            v.evento_pendiente = None
        if v.vivo and v.estado == "En camino":
            v.vivo = False
            if str(v.unique_id) not in model.removed_ids:
                model.removed_ids.append(str(v.unique_id))

    model.fila_verificacion.clear()
    model.fila_mampara.clear()
    model.fila_casilla.clear()
    model.verificadores = [True] * len(model.verificadores)
    model.mamparas = [True] * len(model.mamparas)
    for c in model.casillas:
        c.disponible = True

    minutos = model.random.randint(INSPECCION_MIN, INSPECCION_MAX)
    model.schedule_event(model.evento_inspeccion, after=minutos)


def inspeccion(model, seguro=None):
    """El presidente de casilla revisa el salón. seguro: su decisión, si ya existe; si no, se sortea."""
    t = float(model.time)
    if seguro is None:
        seguro = model.random.random() < P_REANUDAR
    resultado = "resumed" if seguro else "closed"
    _emitir(model, {"event": "inspection", "minutes": int(t - model.quake_step), "result": resultado, "t": t},
            "El presidente de casilla revisa el salón y "
            + ("se reanuda la votación" if seguro else "no es seguro seguir"))
    if not seguro:
        return

    # Los que regresan: mismo id, otra vez "En camino" a la entrada; al llegar deciden formarse y
    # se vuelve a aplicar el ceder lugar (llegar() del modelo).
    for v in model.evacuados:
        if model.random.random() >= P_REGRESO:
            continue
        v.estado = "En camino"
        v.vivo = True
        v.salida = 0.0
        if str(v.unique_id) in model.removed_ids:   # si no, Unity lo vuelve a quitar en cada respuesta
            model.removed_ids.remove(str(v.unique_id))
        v.mover_a(model.mapa_celdas["entrada"])
        v.evento_pendiente = model.schedule_event(v.llegar, after=model.random.randint(1, 3))
    model.evacuados = [v for v in model.evacuados if v.estado == "Evacuado"]
