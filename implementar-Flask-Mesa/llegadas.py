"""llegadas.py — parte de José (JoseR-Ruiz) sobre ProcesoElectoralModel.

Basado en la investigación "Fundamento Estadístico, Operativo y Multiagente".
Parámetros en perfiles_llegadas.py (VOTING_PROFILE = realistic | stress | demo; por
defecto demo).

  - Llegadas: Poisson no homogéneo por minuto (pico mañana, valle, repunte).
  - Clima: cadena de Markov de 4 estados -> weather_changed. Multiplica la tasa
    de llegada; de los que la lluvia detiene, 85 % llega después (rebote) y
    15 % ya no viene (quedan "En camino" = no llegaron, como el .py).
  - Autobús: Binomial truncada -> bus_arrived. Solo adelanta votantes; N igual.
  - Formarse o no: logística con zona libre y motivación individual.
  - Ceder el lugar: empatía Beta que baja con la espera -> yield_decision.
  - Abandono en la fila: paciencia Weibull contra espera efectiva -> abandoned
    con reason "long_wait".

Ganchos en proceso_electoral_mflask.py (marcados con "# José"):
  __init__            llegadas.configurar(self)     (en lugar del randint(1, 4))
  step()              llegadas.minuto(self)
  Votante             decidir_formarse / decidir_ceder delegan aquí; llegar() y abandonar()
  evento_terremoto()  llegadas.cancelar_llegadas(self)

Al juntar main con lo de Pepe, Tellez y Max (cuando entre su PR) hacen falta además:
  _actualizar_cierre  no cerrar mientras llegadas_pendientes(self) > 0
  solicitar_cierre()  llegadas.cancelar_llegadas(self)
  _intentar_robo      contar llegadas_pendientes como jornada en curso
  earthquake.py       quitar el schedule_event(v.llegar) de los que regresan (decidir_en_entrada
                      ya los hace decidir); el sismo pausa las llegadas (_votacion_suspendida).
"""

import math
import os
from random import Random

from perfiles_llegadas import ESTADOS_CLIMA, PERFILES_LLEGADAS, TIEMPOS_SERVICIO_BASE

FUERA_DE_LA_PUERTA = [10, 0]          # D_IN: Unity los hace aparecer afuera


# ----------------------------------------------------------------- azar
def _poisson(rng, lam):
    if lam <= 0:
        return 0
    if lam > 50:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    limite, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limite:
            return k
        k += 1


def _binomial(rng, n, p):
    return sum(1 for _ in range(n) if rng.random() < p)


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def _votantes(model):
    """Solo los votantes. Con lo de Pepe los funcionarios también son agentes y el modelo
    trae model.votantes; mientras no esté, todos los agentes son votantes."""
    return getattr(model, "votantes", model.agents)


def _tomar(rng, lista, k):
    k = min(k, len(lista))
    idx = sorted(rng.sample(range(len(lista)), k), reverse=True)
    return [lista.pop(i) for i in idx]


def evento(model, tipo, votante=None, mensaje="", **campos):
    """Registra el evento con registrar_evento del modelo y le agrega los campos
    del contrato que le tocan a José (by, to, accepted, weather, count, reason)."""
    model.registrar_evento(tipo=tipo, votante=votante, mensaje=mensaje)
    model.eventos_minuto[-1].update(campos)


# ----------------------------------------------------------------- arranque
def configurar(model, perfil=None):
    """Va en __init__ después de crear a los votantes (en lugar del randint)."""
    cfg = PERFILES_LLEGADAS[perfil or os.environ.get("VOTING_PROFILE", "demo")]
    # Flujo aleatorio propio (como random_electoral de Tellez): las llegadas y el clima no mueven
    # los sorteos de la jornada, del robo ni del sismo, y las pruebas de los demás siguen igual.
    r = model.random_llegadas = Random(f"llegadas:{model.random.getstate()!r}")
    model.cfg_llegadas = cfg
    # Tiempos de verificación, mampara y urna: los del perfil o, si no trae, los originales del .py
    model.tiempos_servicio = {**TIEMPOS_SERVICIO_BASE, **cfg.get("tiempos_servicio", {})}
    model.duracion_jornada = cfg["T"]
    model.edad_prioridad = cfg["edad_prioridad"]
    model.clima = "clear"
    model.pendientes = []             # todavía no salen de su casa
    model.retrasados = []             # delayed_pool: los detuvo la lluvia
    model.no_vinieron = []            # abstención por clima
    model.autobuses, model.ultimo_autobus = 0, None
    model.llegadas_cerradas = False
    w = cfg["pesos_horarios"]
    T = model.duracion_jornada
    model.peso_tick = [w[min(9, (10 * t) // T)] for t in range(T)]

    for v in _votantes(model):        # solo votantes: los funcionarios (Pepe) también son agentes
        if r.random() < cfg["fraccion_prioritaria"]:      # 60+ (IEPC Jalisco 2024)
            v.edad = r.randint(model.edad_prioridad, model.edad_max)
        else:
            v.edad = r.randint(model.edad_min, model.edad_prioridad - 1)
        v.prioridad = v.edad >= model.edad_prioridad
        v.paciencia = _clip(r.weibullvariate(cfg["paciencia_escala"], cfg["paciencia_k"]),
                            *cfg["paciencia_clip"])
        v.motivacion = r.uniform(*cfg["motivacion"])
        v.empatia = r.betavariate(*cfg["ceder_beta"])
        v.espera_efectiva = 0.0
        v.hora_fila = None
        v.lugar_previo = None
        v.vivo = False                # no se manda a Unity hasta que llega
        v.pos = list(FUERA_DE_LA_PUERTA)
        model.pendientes.append(v)


def llegadas_pendientes(model):
    """Para el cierre (done): cuántos todavía pueden llegar."""
    return len(model.pendientes) + len(model.retrasados)


def cancelar_llegadas(model):
    """Terremoto o cierre: ya no llega nadie más."""
    model.no_vinieron += model.pendientes + model.retrasados
    model.pendientes, model.retrasados = [], []
    model.llegadas_cerradas = True


def sacar_de_llegadas(model, *votantes):
    """Para pruebas que mueven votantes a mano (antes: v.evento_pendiente.cancel()).
    Quedan como antes de este módulo: vivos, en la entrada y sin llegar solos."""
    for v in votantes:
        if v in model.pendientes:
            model.pendientes.remove(v)
        if v in model.retrasados:
            model.retrasados.remove(v)
        v.llegada_manual = True
        v.vivo = True
        v.pos = list(model.mapa_celdas["entrada"])


# ----------------------------------------------------------------- cada minuto
def minuto(model):
    """Va en step(). Mientras revisan el salón tras el sismo (Max) no sale nadie de su casa;
    si la revisión reanuda, las llegadas siguen; si cierra, solicitar_cierre las cancela."""
    if not model.llegadas_cerradas:
        actualizar_clima(model)
        if not getattr(model, "_votacion_suspendida", False):
            llegada_autobus(model)
            llegadas_del_minuto(model)
    decidir_en_entrada(model)
    abandono_por_espera(model)


def actualizar_clima(model):
    cfg = model.cfg_llegadas
    i = ESTADOS_CLIMA.index(model.clima)
    fila = list(cfg["matriz_clima"][i])
    if cfg["ciclo_vespertino"] and i == 0:           # más lluvia por la tarde
        fila[1] *= 0.5 if model.current_step < model.duracion_jornada / 2 else 1.5
        fila[0] = 1.0 - sum(fila[1:])
    r, acum, nuevo = model.random_llegadas.random(), 0.0, model.clima
    for estado, p in zip(ESTADOS_CLIMA, fila):
        acum += p
        if r < acum:
            nuevo = estado
            break
    if nuevo != model.clima:
        model.clima = nuevo
        evento(model, "weather_changed", mensaje=f"Cambia el clima: {nuevo}", weather=nuevo)


def _llega(model, v):
    """Aparece afuera de D_IN y camina a la entrada."""
    v.vivo = True
    v.pasos_en_transito = 0
    v.mover_a(model.mapa_celdas["entrada"])


def llegada_autobus(model):
    cfg = model.cfg_llegadas
    u = model.current_step / model.duracion_jornada
    lo, hi = cfg["bus_ventana"]
    if not (lo <= u <= hi) or model.autobuses >= cfg["bus_max"]:
        return
    if (model.ultimo_autobus is not None
            and model.current_step - model.ultimo_autobus < cfg["bus_cooldown"]):
        return
    R = len(model.pendientes)
    if R < cfg["bus_min"]:
        return
    p_tick = 1 - (1 - min(cfg["bus_prob_jornada"], 0.999)) ** (1 / ((hi - lo) * model.duracion_jornada))
    if model.random_llegadas.random() >= p_tick:
        return
    b = _clip(_binomial(model.random_llegadas, cfg["bus_n"], cfg["bus_p"]),
              cfg["bus_min"], cfg["bus_max_tam"])
    b = min(b, R, max(1, model.num_votantes // 4))
    grupo = _tomar(model.random_llegadas, model.pendientes, b)
    model.autobuses += 1
    model.ultimo_autobus = model.current_step
    evento(model, "bus_arrived", mensaje=f"Llega un autobús con {b} votantes", count=b)
    for v in sorted(grupo, key=lambda v: v.unique_id):
        _llega(model, v)


def llegadas_del_minuto(model):
    cfg = model.cfg_llegadas
    tick = model.current_step - 1
    if tick >= model.duracion_jornada:               # cerró: ya no llega nadie
        cancelar_llegadas(model)
        return
    m = cfg["multiplicador_clima"][model.clima]
    nuevos = []

    R = len(model.pendientes)
    if R:                                            # NHPP reescalado al remanente
        lam = R * model.peso_tick[tick] / sum(model.peso_tick[tick:])
        if tick == model.duracion_jornada - 1:
            directos = round(R * m)
            suprimidos = R - directos
        else:
            directos = min(_poisson(model.random_llegadas, lam * m), R)
            suprimidos = min(_poisson(model.random_llegadas, lam * (1 - m)), R - directos)
        nuevos += _tomar(model.random_llegadas, model.pendientes, directos)
        for v in _tomar(model.random_llegadas, model.pendientes, suprimidos):
            if model.random_llegadas.random() < cfg["rebote"]:
                model.retrasados.append(v)
            else:
                model.no_vinieron.append(v)

    gamma = cfg["drenaje"][model.clima]              # rebote al despejarse
    if tick == model.duracion_jornada - 1:
        gamma = 1.0 if model.clima in ("clear", "light_rain") else 0.0
    vuelven = [v for v in model.retrasados if model.random_llegadas.random() < gamma]
    for v in vuelven:
        model.retrasados.remove(v)
    nuevos += vuelven

    for v in sorted(nuevos, key=lambda v: v.unique_id):
        _llega(model, v)


def decidir_en_entrada(model):
    """Los que llegaron a la entrada (o tras arrival_timeout_steps) deciden."""
    entrada = list(model.mapa_celdas["entrada"])
    for v in sorted(_votantes(model), key=lambda v: v.unique_id):
        if not v.vivo or v.estado != "En camino" or getattr(v, "llegada_manual", False):
            continue
        v.pasos_en_transito += 1
        if (v.llego_a_destino and v.celda_destino == entrada) \
                or v.pasos_en_transito >= model.arrival_timeout_steps:
            v.llegar()


# ----------------------------------------------------------------- decisiones
def prob_balk(model, v, L):
    cfg = model.cfg_llegadas
    if L <= cfg["balk_L_min"]:
        return 0.0
    return 1.0 / (1.0 + math.exp(-cfg["balk_k"] * (L - cfg["balk_L50"] * v.motivacion)))


def decidir_formarse(model, v, L):
    return "Abandonar" if model.random_llegadas.random() < prob_balk(model, v, L) else "Formarse"


def decidir_ceder(model, quien, delante):
    cfg = model.cfg_llegadas
    espera = model.current_step - quien.hora_fila if quien.hora_fila is not None else 0
    p = (quien.empatia - cfg["ceder_pena_espera"] * espera
         - cfg["ceder_pena_frente"] * max(0, delante - 10))
    return model.random_llegadas.random() < _clip(p, *cfg["ceder_clip"])


def abandono_por_espera(model):
    cfg = model.cfg_llegadas
    for i, v in enumerate(list(model.fila_verificacion)):
        avanzo = v.lugar_previo is not None and i < v.lugar_previo
        v.lugar_previo = i
        if i < 3:
            v.espera_efectiva += 0.5
        elif avanzo or v.orden == "move":
            v.espera_efectiva += 1.0
        else:
            v.espera_efectiva += cfg["peso_estancado"]
        if v.espera_efectiva >= v.paciencia:
            model.fila_verificacion.remove(v)
            v.abandonar(razon="long_wait")
