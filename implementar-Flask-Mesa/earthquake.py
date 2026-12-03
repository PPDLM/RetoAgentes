"""Terremoto, evacuación y revisión después del sismo (parte de Max).

Los eventos salen como dice el contrato de Unity (docs/API_CONTRACT.md del repo de Unity), porque Unity
solo lee los eventos que traen la llave "event":

    {"event": "external_event", "type": "earthquake", "t": 19.0}
    {"event": "evacuated", "agent_id": "4", "from_state": "in_booth", "t": 19.0}
    {"event": "inspection", "minutes": 15, "result": "resumed", "t": 34.0}

Al temblar se suspende la votación: los votantes del salón evacúan, los que venían en camino ya no entran
y los funcionarios dejan sus mesas. La casilla NO se cierra en ese momento; lo decide la revisión:
  - resumed: los funcionarios regresan a sus mesas y algunos evacuados vuelven a formarse.
  - closed: se cierra por seguridad con model.solicitar_cierre("unsafe") (el cierre de Tellez).

En proceso_electoral_mflask.py solo hay tres llamadas a este archivo: programar() en el __init__,
y evento_terremoto() / evento_inspeccion(), que son las que agenda Mesa.
"""
from random import Random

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
    """earthquake_mode del body de /init. Fuera de Flask (pruebas): "always"."""
    try:
        from flask import has_request_context, request
    except ImportError:
        return "always"
    if has_request_context():
        return (request.get_json(silent=True) or {}).get("earthquake_mode", "always")
    return "always"


def elegir_minuto(rng, mode="always"):
    """Minuto del terremoto, o None si en esta corrida no hay (para quien no use programar())."""
    if mode == "off":
        return None
    if mode == "probability" and rng.random() >= QUAKE_PROBABILITY:
        return None
    return rng.randint(QUAKE_MIN, QUAKE_MAX)


def programar(model, con_terremoto=True, mode=None):
    """Va en el __init__ del modelo. Regresa el minuto sorteado aunque no haya sismo (el robo lo usa).

    Siempre se sortea el minuto primero, igual que antes, para no cambiar los sorteos de las corridas con
    semilla. La decisión de "probability" usa su propio generador por la misma razón.
    """
    minuto = model.random.randint(QUAKE_MIN, QUAKE_MAX)
    mode = "off" if not con_terremoto else (mode or leer_earthquake_mode())
    if mode == "probability":
        hay_sismo = Random(f"sismo:{model.random.getstate()!r}").random() < QUAKE_PROBABILITY
    else:
        hay_sismo = mode != "off"

    model.quake_step = minuto if hay_sismo else None
    model.evacuados = []
    model._evento_inspeccion = None
    # LOW: en el mismo minuto, primero las llegadas y luego el sismo.
    model._evento_sismo = (model.schedule_event(model.evento_terremoto, at=minuto, priority=Priority.LOW)
                           if hay_sismo else None)
    return minuto


def _emitir(model, evento, texto):
    print(f"[Min {model.time:4.0f}] {texto}")
    model.eventos_minuto.append(evento)
    model.historial_unity.append(evento)


def terremoto(model):
    t = float(model.time)
    model.quake_step = int(model.time)   # el minuto en que tembló (también si se lanza a mano)
    model._votacion_suspendida = True
    _emitir(model, {"event": "external_event", "type": "earthquake", "t": t},
            "ALERTA: TERREMOTO - La casilla se evacúa y la votación se detiene")

    en_sitio = sorted((v for v in model.votantes if v.vivo and v.estado not in FUERA_DEL_SALON),
                      key=lambda v: v.unique_id)
    for v in en_sitio:
        anterior = v.estado
        _emitir(model, {"event": "evacuated", "agent_id": str(v.unique_id),
                        "from_state": ESTADO_CONTRATO.get(anterior, "waiting_verification"), "t": t},
                f"Votante {v.unique_id:02d} evacuado (Estaba: {anterior})")
        v.estado = "Evacuado"
        v.salida = model.time
        v.recurso_asignado = None          # si estaba en la urna, su voto no se cuenta
        v.funcionario = None
        v.mover_a(model.mapa_celdas["salida"])
    model.evacuados = list(en_sitio)

    # Se cancela todo lo pendiente de los votantes; los que venían en camino nunca entran.
    for v in model.votantes:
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
    for funcionario in model.funcionarios:   # dejan su mesa y salen; regresan si la revisión lo permite
        funcionario.evacuar()
    model.mamparas = [True] * len(model.mamparas)
    for c in model.casillas:
        c.disponible = True

    minutos = model.random.randint(INSPECCION_MIN, INSPECCION_MAX)
    model._evento_inspeccion = model.schedule_event(model.evento_inspeccion, after=minutos)


def inspeccion(model, seguro=None):
    """El presidente de casilla revisa el salón. seguro: su decisión, si ya existe; si no, se sortea."""
    pendiente, model._evento_inspeccion = model._evento_inspeccion, None
    if pendiente is not None and getattr(pendiente, "time", model.time) > model.time:
        pendiente.cancel()   # se llamó a mano (pruebas) antes de su minuto: que no se repita después
    t = float(model.time)
    if seguro is None:
        seguro = model.random.random() < P_REANUDAR
    resultado = "resumed" if seguro else "closed"
    _emitir(model, {"event": "inspection", "minutes": int(t - model.quake_step), "result": resultado, "t": t},
            "El presidente de casilla revisa el salón y "
            + ("se reanuda la votación" if seguro else "no es seguro seguir"))

    if not seguro:
        model.solicitar_cierre("unsafe")     # polls_closed con reason "unsafe" (Tellez)
        return

    model._votacion_suspendida = False
    for funcionario in model.funcionarios:   # cada quien regresa a su mesa
        funcionario.votante_actual = None
        funcionario.estado = "Libre"

    # Los que regresan: mismo id, otra vez "En camino"; al llegar deciden formarse y se vuelve a
    # aplicar el ceder lugar (llegar() del modelo).
    for v in model.evacuados:
        if model.random.random() >= P_REGRESO:
            continue
        v.estado = "En camino"
        v.vivo = True
        v.salida = 0.0
        v.pasos_en_transito = 0
        if str(v.unique_id) in model.removed_ids:   # si no, Unity lo vuelve a quitar
            model.removed_ids.remove(str(v.unique_id))
        v.mover_a(model.mapa_celdas["entrada"])
        # Sin llegada programada: llegadas.decidir_en_entrada (José) lo hace decidir al llegar a la entrada
        # o tras arrival_timeout_steps; si además se programara llegar(), se formaría dos veces.
    model.evacuados = [v for v in model.evacuados if v.estado == "Evacuado"]
    model.asignar_verificadores()
