from collections import Counter, deque
import json
from os import getenv
from random import Random

import mesa
from mesa.agent import AgentSet
from mesa.time import Priority, Schedule

from personalidades import asignar_personalidad, seleccionar_voto, validar_configuracion
from acta_electoral import ActaElectoral

BALLOT_THEFT_PROBABILITIES = {"off": 0.0, "realistic": 0.0005, "high_risk": 0.05, "demo": 0.80}
BALLOT_LOSS_PROBABILITY = 0.25
MIN_BALLOTS_IN_URN = 1
PREP_SUCCESS_PROBABILITY = 0.95
PREP_RETRY_DELAY_STEPS = 1
PREP_MAX_ATTEMPTS = 3
ESTADOS_DE_SALIDA = ("Finalizado", "Abandonó", "Evacuado")

# --- Funcionario de verificación (lista nominal) ---
# SUPUESTO: probabilidad de que un votante no aparezca en la lista nominal de su casilla
PROBABILIDAD_NO_EN_LISTA = 0.02
# Valor del campo "reason" del evento "abandoned" cuando el funcionario rechaza al votante.
# PENDIENTE: confirmar con Unity (Raymundo) qué valores acepta.
MOTIVO_RECHAZO_LISTA = "not_in_voter_list"
UMBRAL_FILA_LARGA = 5  # Desde cuántas personas en fila el funcionario agiliza la revisión
POSICIONES_ATENCION_PREFERENTE = 3  # Hasta qué lugar de la fila busca adultos mayores para llamarlos primero
DURACION_RECHAZO = 1  # Minutos que la mesa queda ocupada explicándole al votante por qué no puede votar

ESTADOS_UNITY = {
    "En camino": "en_route",
    "Esperando verificación": "waiting_verification",
    "Yendo a verificación": "en_route",
    "Verificando": "verifying",
    "Esperando mampara": "waiting_booth",
    "Yendo a mampara": "en_route",
    "En mampara": "in_booth",
    "Esperando casilla": "waiting_ballot_box",
    "Yendo a casilla": "en_route",
    "En casilla": "at_ballot_box",
    "Finalizado": "finished",
    "Abandonó": "abandoned",
    "Evacuado": "evacuated",
}

class Casilla:# Clase para representar la casilla electoral y llevar el conteo de votos por candidato
    """Representa una urna electoral y lleva el conteo de votos válidos."""

    def __init__(self, numero: int, candidatos: list[str]):
        self.id = numero
        self.disponible = True
        self.votos = {candidato: 0 for candidato in candidatos}
        self.votos_nulos = 0
# Método para registrar un voto para un candidato específico
    def registrar_voto(self, voto: str | None) -> None: # voto puede ser un candidato o "Voto Nulo"
        if voto in self.votos:
            self.votos[voto] += 1
        else:
            self.votos_nulos += 1

    @property
    def depositados(self) -> int:
        return sum(self.votos.values()) + self.votos_nulos

    def sustraer_boletas(self, rng: Random) -> int:
        depositados = self.depositados
        if depositados < MIN_BALLOTS_IN_URN:
            return 0

        perdidos = max(1, sum(rng.random() < BALLOT_LOSS_PROBABILITY for _ in range(depositados)))
        categorias = [*self.votos, None]
        cantidades = [*self.votos.values(), self.votos_nulos]
        # Sacamos boletas al azar de las que quedaron en la urna
        for categoria in rng.sample(categorias, perdidos, counts=cantidades):
            if categoria is None:
                self.votos_nulos -= 1
            else:
                self.votos[categoria] -= 1
        return perdidos


class Votante(mesa.Agent):
    """Agente ciudadano que recorre las etapas de la casilla electoral."""

    def __init__(self, model: "ProcesoElectoralModel"): # model es una referencia al modelo que contiene al agente
        super().__init__(model)  # Asigna self.unique_id automáticamente y registra en model.agents
        self.estado = "En camino"
        self.llegada = 0.0
        self.salida = 0.0
        self.edad = self.random.randint(self.model.edad_min, self.model.edad_max) # Edad aleatoria, entre edad_min y edad_max, edad_min y edad_max se definen en el modelo
        self.voto: str | None = None # Voto elegido, puede ser un candidato o "Voto Nulo"
        # A cada votante le toca una personalidad cuando se crea
        self.personalidad = asignar_personalidad(model.random_electoral)
        self.recurso_asignado: int | None = None # Índice del recurso (verificador, mampara o casilla) asignado al votante
        self.evento_pendiente = None # Referencia al evento programado en el calendario DEVS, para poder cancelarlo si es necesario
        # Solo el funcionario lo descubre al revisar su credencial; se sortea con su propio flujo aleatorio
        self.en_lista_nominal: bool = model.random_lista.random() >= PROBABILIDAD_NO_EN_LISTA
        self.funcionario: "Funcionario | None" = None # Funcionario que lo está atendiendo en verificación

        # Estado físico y de navegación (sincronizado con Unity)
        self.vivo: bool = True
        self.pos: list[int] = list(self.model.mapa_celdas["entrada"])
        self.celda_destino: list[int] = list(self.model.mapa_celdas["entrada"])
        self.orden: str = "hold"  # "move" | "hold"
        self.llego_a_destino: bool = False
        self.atorado: bool = False
        self.percepcion: list = []

        self.duracion_pendiente: int = 0

        self.duracion_pendiente: int = 0
        self.pasos_en_transito: int = 0  # Para timeout de 5 minutos en tránsito
        self.prioridad: bool = self.edad >= self.model.edad_prioridad
    # --- Helpers de navegación hacia Unity ---

    def mover_a(self, celda: list[int] | tuple[int, int]) -> None:
        destino = list(celda)
        if destino != self.celda_destino:
            self.pasos_en_transito = 0
        if self.pos == destino:
            self.celda_destino = destino
            self.orden = "hold"
            self.llego_a_destino = True
        else:
            self.celda_destino = destino
            self.orden = "move"
            self.llego_a_destino = False

    def detener(self) -> None:
        self.orden = "hold"


    # --- Decisiones autónomas del agente ---

    def elegir_candidato(self) -> None:
        # En la mampara decide su voto y ya no lo vuelve a sortear
        if self.voto is None:
            self.voto = seleccionar_voto(self.model.random_electoral, self.personalidad, self.model.candidatos)

    def decidir_formarse(self, personas_en_fila: int) -> str: 
        n = self.model.num_votantes # Número total de votantes en el modelo

        # Determina la probabilidad de abandonar la fila según el porcentaje de personas en la fila
        if personas_en_fila < round(n * 0.20): 
            probabilidad = 0.10
        elif personas_en_fila < round(n * 0.40):
            probabilidad = 0.40
        else:
            probabilidad = 0.80

        # aqui el agente decide si abandonar o formarse en la fila según la probabilidad calculada}
        if self.random.random() < probabilidad:
            return "Abandonar"  
        else :
            return "Formarse" 

    # Desicion para ceder un lugar, segun la edad y que tan atras este
    # Entre más joven seas y más atrás estés en la fila, es más probable que cedas.
    # -> bool: Devuelve True si el votante decide ceder su lugar al recién llegado, False en caso contrario
    def decidir_ceder(self, recien_llegado: "Votante", posicion: int, largo_fila: int) -> bool: 

    
        if self.edad >= self.model.edad_prioridad and recien_llegado.edad <= self.edad:
            return False

        factor_posicion = (posicion + 1) / largo_fila
        factor_edad = (self.model.edad_max - self.edad) / (self.model.edad_max - self.model.edad_min) 
        probabilidad = factor_edad * factor_posicion
        return self.random.random() < probabilidad

    # --- Eventos discretos del ciclo de votación ---
    # en esta parte es donde quitamos lo de heapq y lo llevamos a la parte de mesa, 
    # ya que mesa tiene su propio scheduler y no necesitamos manejarlo manualmente

    # EVENTO 1: LLEGADA A LA CASILLA
    # Evento de llegada del votante a la casilla, decide si formarse o abandonar, 
    # y si se forma, se coloca en la fila de verificación
    def llegar(self) -> None: # -> None: indica que la función no devuelve ningún valor
        self.evento_pendiente = None 
        self.llegada = self.model.time
        personas_en_fila = len(self.model.fila_verificacion)

        if self.decidir_formarse(personas_en_fila) == "Abandonar":
            self.estado = "Abandonó"
            self.salida = self.model.time
            self.mover_a(self.model.mapa_celdas["salida"])
            self.model.registrar_evento(
                tipo="abandoned",
                votante=self,
                mensaje=f"Votante {self.unique_id:02d} decide abandonar la casilla",
            )
            return

        self.estado = "Esperando verificación"
        self.model.registrar_evento(
            tipo="joined_queue",
            votante=self,
            mensaje=f"Votante {self.unique_id:02d} ({self.edad} años) decide formarse",
        )

        # Cortesía hacia adultos mayores en la fila de verificación
        if self.edad >= self.model.edad_prioridad and personas_en_fila > 0:
            pos = personas_en_fila
            for i in range(personas_en_fila - 1, -1, -1): # Itera desde el final de la fila hacia el inicio, es desde personas_en_fila -1 de -1 en -1 
                persona = self.model.fila_verificacion[i] # Obtiene la persona en la posición i

                # Si la persona decide ceder su lugar, actualiza la posición y registra el evento
                if persona.decidir_ceder(self, i, personas_en_fila):
                    pos = i
                    tipo="yield_decision"
                    print(
                        f"        Votante {persona.unique_id:02d} ({persona.edad} años) "
                        f"cede su lugar a Votante {self.unique_id:02d} ({self.edad} años)"
                    )

                # Si la persona no cede su lugar, se detiene la iteración y registra el evento
                else:
                    print(
                        f"        Votante {persona.unique_id:02d} ({persona.edad} años) "
                        f"no cede su lugar a Votante {self.unique_id:02d} ({self.edad} años)"
                    )
                    break

        # Si se encontró una posición para ceder, inserta al votante en esa posición; de lo contrario, lo agrega al final de la fila
            self.model.fila_verificacion.insert(pos, self)
        else:
            self.model.fila_verificacion.append(self)

        self.model.asignar_verificadores() # Asigna verificadores a los votantes en la fila, para que puedan pasar a la etapa de verificación
        
    #Es el método que arranca el temporizador (schedule_event) únicamente cuando Unity confirma que el avatar ya llegó físicamente al módulo (arrived: true).
    def iniciar_atencion_en_recurso(self) -> None:
            self.pasos_en_transito = 0
            """Se dispara cuando Unity confirma que el votante llegó físicamente al módulo asignado."""
            if self.estado == "Yendo a verificación":
                self.estado = "Verificando"
                self.detener()
                # Comunicación votante -> funcionario: "ya llegué a tu mesa"
                self.funcionario.recibir_votante(self)

            elif self.estado == "Yendo a mampara":
                self.estado = "En mampara"
                self.detener()
                self.elegir_candidato()
                self.evento_pendiente = self.model.schedule_event(
                    self.finalizar_mampara,
                    after=self.duracion_pendiente,
                )
                self.model.registrar_evento(
                    tipo="booth_started",
                    votante=self,
                    station_id=f"M{self.recurso_asignado + 1}",
                    mensaje=f"Votante {self.unique_id:02d} inicia mampara {self.recurso_asignado + 1}",
                )

            elif self.estado == "Yendo a casilla":
                self.estado = "En casilla"
                self.detener()
                self.evento_pendiente = self.model.schedule_event(
                    self.finalizar_casilla,
                    after=self.duracion_pendiente,
                )
                self.model.registrar_evento(
                    tipo="deposit_started",
                    votante=self,
                    station_id=f"C{self.recurso_asignado + 1}",
                    mensaje=f"Votante {self.unique_id:02d} deposita voto en casilla {self.recurso_asignado + 1}",
                )

    # EVENTO 2: VERIFICACIÓN (la conduce el Funcionario)
    # Mensaje funcionario -> votante: "pasa a mi mesa"
    def recibir_llamado(self, funcionario: "Funcionario") -> None:
        self.funcionario = funcionario
        self.recurso_asignado = funcionario.estacion
        self.estado = "Yendo a verificación"
        self.mover_a(funcionario.celda)

        if self.llego_a_destino:
            self.iniciar_atencion_en_recurso()

    # Mensaje funcionario -> votante: resultado de la revisión en la lista nominal.
    # El votante reacciona: si lo aceptan se forma para la mampara, si no, se va de la casilla.
    def recibir_veredicto(self, aceptado: bool, motivo: str | None = None) -> None:
        station = self.funcionario.station_id
        self.funcionario = None
        self.recurso_asignado = None

        if aceptado:
            self.estado = "Esperando mampara"
            self.model.fila_mampara.append(self)
            self.model.registrar_evento(
                tipo="FinVerificacion",
                votante=self,
                station_id=station,
                mensaje=f"Votante {self.unique_id:02d} termina verificación {station[1:]} y pasa a fila de mampara",
            )
            return

        self.estado = "Abandonó"
        self.salida = self.model.time
        self.mover_a(self.model.mapa_celdas["salida"])
        self.model.registrar_evento(
            tipo="abandoned",
            votante=self,
            station_id=station,
            reason=motivo,
            mensaje=f"Votante {self.unique_id:02d} no está en la lista nominal y sale de la casilla",
        )

    # EVENTO 3: MAMPARA
    def finalizar_mampara(self) -> None:
        self.evento_pendiente = None
        idx = self.recurso_asignado
        self.model.mamparas[idx] = True
        self.recurso_asignado = None

        self.estado = "Esperando casilla"
        self.model.fila_casilla.append(self)
        self.model.registrar_evento(
            tipo="FinMampara",
            votante=self,
            station_id=f"M{idx + 1}",
            mensaje=f"Votante {self.unique_id:02d} sale de mampara {idx + 1} hacia la urna",
        )

        self.model.asignar_mamparas()
        self.model.asignar_casillas()

    # EVENTO 4: CASILLA
    def finalizar_casilla(self) -> None:
        if self.estado != "En casilla" or self.recurso_asignado is None or self.voto is None:
            return
        self.evento_pendiente = None
        idx = self.recurso_asignado
        station = f"C{idx + 1}"
        urna = self.model.casillas[idx]
        # La boleta cuenta hasta que termina de depositarla
        urna.registrar_voto(self.voto)
        urna.disponible = True
        self.recurso_asignado = None

        self.estado = "Finalizado"
        self.salida = self.model.time
        self.mover_a(self.model.mapa_celdas["salida"])
        self.model.registrar_evento(
            tipo="vote_counted",
            votante=self,
            station_id=station,
            mensaje=f"Votante {self.unique_id:02d} deposita voto y sale de la casilla",
        )
        self.model.asignar_casillas()


class Funcionario(mesa.Agent):
    """Funcionario de casilla que revisa credenciales contra la lista nominal en una mesa de verificación (V1–V3).

    Estados: Libre -> Llamando -> Revisando credencial -> Aceptando | Rechazando -> Libre,
    y desde cualquiera pasa a Evacuando si hay terremoto (estado final).
    Nunca se reporta a Unity como agente; Unity solo ve sus eventos (verification_started).
    """

    def __init__(self, model: "ProcesoElectoralModel", estacion: int):
        super().__init__(model)
        self.estacion = estacion # Índice de su mesa de verificación (0, 1, 2)
        self.station_id = f"V{estacion + 1}"
        self.celda: list[int] = list(model.mapa_celdas["verificadores"][estacion])
        self.estado = "Libre"
        self.votante_actual: Votante | None = None
        self.evento_pendiente = None # Su evento DEVS (fin de revisión o de rechazo), para poder cancelarlo
        self.duracion_revision: int = 0
        self.atendidos = 0 # Votantes aceptados
        self.rechazados = 0 # Votantes que no estaban en la lista nominal

    @property
    def libre(self) -> bool:
        return self.estado == "Libre"

    # --- Reglas de decisión ---

    # R1: Percibe la fila y decide a quién llamar.
    # Atención preferente: si hay un adulto mayor entre los primeros lugares lo llama a él, si no, al primero.
    def elegir_votante(self, fila: deque["Votante"]) -> int:
        for i, votante in enumerate(list(fila)[:POSICIONES_ATENCION_PREFERENTE]):
            if votante.prioridad:
                return i
        return 0

    # R2: Decide cuánto tarda la revisión según lo que percibe.
    # Si la fila es larga agiliza (-1 min); si el votante es adulto mayor le ayuda (+1 min).
    def decidir_duracion(self, votante: "Votante", largo_fila: int) -> int:
        duracion = self.random.randint(2, 7)
        if largo_fila >= UMBRAL_FILA_LARGA:
            duracion -= 1
        if votante.prioridad:
            duracion += 1
        return max(1, duracion)

    # --- Acciones y comunicación con el votante ---

    def llamar_siguiente(self) -> None:
        fila = self.model.fila_verificacion
        if not self.libre or not fila:
            return
        largo_fila = len(fila)
        idx = self.elegir_votante(fila)
        votante = fila[idx]
        del fila[idx]

        self.votante_actual = votante
        self.estado = "Llamando"
        self.duracion_revision = self.decidir_duracion(votante, largo_fila)
        votante.recibir_llamado(self) # Mensaje funcionario -> votante: "pasa a mi mesa"

    # Mensaje votante -> funcionario: el votante ya está en la mesa (Unity confirmó que llegó)
    def recibir_votante(self, votante: "Votante") -> None:
        if votante is not self.votante_actual or self.estado != "Llamando":
            return
        self.estado = "Revisando credencial"
        self.evento_pendiente = self.model.schedule_event(self.terminar_revision, after=self.duracion_revision)
        self.model.registrar_evento(
            tipo="verification_started",
            votante=votante,
            station_id=self.station_id,
            mensaje=f"Votante {votante.unique_id:02d} inicia verificación {self.estacion + 1}",
        )

    # R3: Al terminar la revisión busca al votante en la lista nominal y le avisa el resultado
    def terminar_revision(self) -> None:
        self.evento_pendiente = None
        votante = self.votante_actual
        self.votante_actual = None

        if votante.en_lista_nominal:
            self.estado = "Aceptando"
            self.atendidos += 1
            votante.recibir_veredicto(aceptado=True)
            self.estado = "Libre"
            self.model.asignar_verificadores()
            self.model.asignar_mamparas()
        else:
            # R4: el rechazo ocupa la mesa un momento más mientras le explica
            self.estado = "Rechazando"
            self.rechazados += 1
            votante.recibir_veredicto(aceptado=False, motivo=MOTIVO_RECHAZO_LISTA)
            self.evento_pendiente = self.model.schedule_event(self.terminar_rechazo, after=DURACION_RECHAZO)

    def terminar_rechazo(self) -> None:
        self.evento_pendiente = None
        self.estado = "Libre"
        self.model.asignar_verificadores()

    # R5: Con el terremoto deja lo que esté haciendo y evacúa
    def evacuar(self) -> None:
        if self.evento_pendiente is not None:
            self.evento_pendiente.cancel()
            self.evento_pendiente = None
        self.votante_actual = None
        self.estado = "Evacuando"


class ProcesoElectoralModel(mesa.Model):
    """Modelo DEVS en Mesa que coordina recursos, filas, eventos y telemetría para Unity."""

    def __init__( # Constructor del modelo, crea agentes Votante y programa eventos
        self,
        num_votantes: int = 5, # Número total de votantes que llegarán a la casilla
        num_verificadores: int = 3, # Número de verificadores disponibles para la etapa de verificación
        num_mamparas: int = 2, # Número de mamparas disponibles para la etapa de votación
        num_casillas: int = 1, # Número de casillas disponibles para la etapa de votación
        candidatos: list[str] | None = None,
        edad_min: int = 18,
        edad_max: int = 90,
        edad_prioridad: int = 65,
        mapa_celdas: dict | None = None,
        rng: int | None = None,
        minuto_cierre: int | None = None,
        con_terremoto: bool = True,
        
    ):
        # Coordenadas de celdas en el grid de Unity
        self.mapa_celdas = mapa_celdas or {
            "entrada": [10, 1],
            "salida": [17, 12],
            "fila_verificacion": [[10, 4], [10, 3], [10, 2], [9, 2], [8, 2]],
            "verificadores": [[6, 6], [10, 6], [14, 6]],
            "fila_mampara": [[9, 10], [9, 9], [9, 8], [9, 7]],
            "mamparas": [[7, 11], [12, 11]],
            "fila_casilla": [[15, 10], [14, 10], [13, 10]],
            "casillas": [[16, 10]],
        }

        if type(num_votantes) is not int or num_votantes < 0:
            raise ValueError("El número de votantes debe ser un entero no negativo.")
        for recurso, cantidad in (("verificadores", num_verificadores), ("mamparas", num_mamparas), ("casillas", num_casillas)):
            if type(cantidad) is not int or not 1 <= cantidad <= len(self.mapa_celdas[recurso]):
                raise ValueError(f"Cantidad de {recurso} incompatible con el mapa de la jornada.")

        super().__init__(rng=rng) # Inicializa el modelo con una semilla aleatoria para reproducibilidad
        if minuto_cierre is not None and minuto_cierre < 1:
            raise ValueError("El minuto de cierre debe ser positivo.")
        self.minuto_cierre = minuto_cierre
        self.motivo_cierre: str | None = None
        self.acta: ActaElectoral | None = None
        self.intentos_prep = 0
        self.resultado_prep: bool | None = None
        self.siguiente_prep: float | None = None
        self.num_votantes = num_votantes # Número total de votantes que llegarán a la casilla
        self.candidatos = candidatos or ["Candidato A", "Candidato B", "Candidato C"] # Lista de candidatos disponibles para la votación
        validar_configuracion(self.candidatos)
        # Deriva un flujo electoral sin consumir sorteos de la jornada ni del robo.
        self.random_electoral = Random(f"electoral:{self.random.getstate()!r}")
        # Otro flujo derivado para la lista nominal, así cambiar su probabilidad no altera el resto de la jornada
        self.random_lista = Random(f"lista_nominal:{self.random.getstate()!r}")
        self.edad_min = edad_min
        self.edad_max = edad_max
        self.edad_prioridad = edad_prioridad

        # Control de sincronización con Flask/Unity
        self.current_step: int = 0
        self.last_ack_step: int = 0
        self.puerta_abierta: bool = True
        self._votacion_suspendida: bool = False
        self.votos_robados: int = 0
        self.crowd_costs: dict[str, float] = {}
        self._costos_unity = False
        self.umbral_congestion: float = 0.85

        # Recursos de la casilla (las mesas de verificación las atienden agentes Funcionario)
        self.num_verificadores = num_verificadores
        self.mamparas = [True] * num_mamparas
        self.casillas = [Casilla(i + 1, self.candidatos) for i in range(num_casillas)]

        # Filas de espera
        self.fila_verificacion: deque[Votante] = deque()
        self.fila_mampara: deque[Votante] = deque()
        self.fila_casilla: deque[Votante] = deque()

        # Registro de eventos para enviar a Unity
        self.historial_unity: list[dict] = []
        self.eventos_minuto: list[dict] = []

        # Recolector de métricas de Mesa
        self.datacollector = mesa.DataCollector( 
            # DataCollector de Mesa para recolectar métricas del modelo y de los agentes,
            #  que se pueden usar para análisis y visualización en Python
            model_reporters={
                "Finalizados": lambda m: len(m.votantes.select(lambda a: a.estado == "Finalizado")),
                "Abandonaron": lambda m: len(m.votantes.select(lambda a: a.estado == "Abandonó")),
                "Evacuados": lambda m: len(m.votantes.select(lambda a: a.estado == "Evacuado")),
                "EnFilaVerificacion": lambda m: len(m.fila_verificacion),
                "RechazadosListaNominal": lambda m: sum(f.rechazados for f in m.funcionarios),
                "FuncionariosLibres": lambda m: sum(f.libre for f in m.funcionarios),
            },
            # Un reporte por tipo de agente, porque votantes y funcionarios tienen atributos distintos
            agenttype_reporters={
                Votante: {"Estado": "estado", "Edad": "edad", "Voto": "voto"},
                Funcionario: {"Estado": "estado", "Atendidos": "atendidos", "Rechazados": "rechazados"},
            },
        )
        self.removed_ids: list[str] = []
        self.ultima_respuesta_sync: dict | None = None
        self.arrival_timeout_steps: int = 5

        # Crear agentes Votante y programar llegadas
        Votante.create_agents(model=self, n=self.num_votantes)
        # Un Funcionario por mesa de verificación; se crean después para que los votantes conserven los ids 1..N
        self.funcionarios: list[Funcionario] = [Funcionario(self, i) for i in range(num_verificadores)]
        tiempo_llegada = 0
        for votante in self.votantes:
            tiempo_llegada += self.random.randint(1, 4)
            votante.evento_pendiente = self.schedule_event(
                votante.llegar,
                at=tiempo_llegada,
                priority=Priority.DEFAULT,
            )

        # Programar evento externo (terremoto) con prioridad alta
        tiempo_terremoto = self.random.randint(10, 25)
        self._evento_sismo = (
            self.schedule_event(self.evento_terremoto, at=tiempo_terremoto, priority=Priority.LOW)
            if con_terremoto else None
        )

        modo_robo = getenv("BALLOT_THEFT_MODE", "realistic").strip().lower()
        if modo_robo not in BALLOT_THEFT_PROBABILITIES:
            raise ValueError(f"BALLOT_THEFT_MODE inválido: {modo_robo!r}")
        probabilidad_robo = BALLOT_THEFT_PROBABILITIES[modo_robo]
        # Sorteamos una vez por jornada si puede haber robo
        if probabilidad_robo and self.random.random() < probabilidad_robo:
            minuto_robo = self.random.randint(1, tiempo_terremoto - 1)
            self.schedule_recurring(
                self._intentar_robo_boletas,
                Schedule(interval=1, start=minuto_robo, end=tiempo_terremoto - 1),
                priority=Priority.LOW,
            )

    @property
    def votantes(self) -> AgentSet:
        """Solo los agentes Votante; los funcionarios nunca se cuentan ni se mandan a Unity."""
        return self.agents_by_type.get(Votante) or AgentSet([], random=self.random)

    # =========================================================================
    # FASE 1 DEL /sync: LEER REPORTES DE UNITY
    # =========================================================================

    #Es el núcleo que lee el JSON de Unity (ack_step, agents, events, crowd_costs) 
    # y hace que model.step() avance exactamente 1 minuto simulado.
    
    def leer_reportes(self, payload: dict) -> None:
        """Procesa ack_step, agents, events y crowd_costs enviados por Unity."""
        self.eventos_minuto.clear()
        self.removed_ids.clear()
        self.last_ack_step = payload.get("ack_step", self.last_ack_step)
        raw_crowd = payload.get("crowd_costs", {})
        self.crowd_costs = (
            {f"{cell['x']},{cell['y']}": cell["cost"] for cell in raw_crowd}
            if isinstance(raw_crowd, list) else raw_crowd if isinstance(raw_crowd, dict) else {}
        )
        self._costos_unity = isinstance(raw_crowd, list)

        agentes_por_id = {str(v.unique_id): v for v in self.votantes}

        reportes = payload.get("agents", [])
        if isinstance(reportes, dict):
            reportes = [{**info, "id": vid} for vid, info in reportes.items() if isinstance(info, dict)]
        for info in reportes:

            if not isinstance(info, dict):
                continue
            vid = str(info.get("id"))
            votante = agentes_por_id.get(vid)
            if not votante or not votante.vivo:
                continue

            # Soporta tanto "pos": [x, y] como "physical_x" / "physical_y"
            if isinstance(info.get("pos"), (list, tuple)) and len(info["pos"]) >= 2:
                votante.pos = [int(round(info["pos"][0])), int(round(info["pos"][1]))]
            elif "physical_x" in info and "physical_y" in info:
                votante.pos = [int(round(info["physical_x"])), int(round(info["physical_y"]))]

            if "stuck" in info:
                votante.atorado = bool(info["stuck"])
            if "sees" in info:
                votante.percepcion = info["sees"]
            elif "sees_queue" in info:
                votante.percepcion = {"sees_queue": info["sees_queue"], "visible_booths": info.get("visible_booths", [])}

           # Soporta arrived: true o status == "arrived"
            ha_llegado = bool(info.get("arrived")) or (
                info.get("status") == "arrived" and votante.pos == votante.celda_destino
            )
            if ha_llegado:
                votante.llego_a_destino = True
                if votante.estado.startswith("Yendo a "):
                    votante.iniciar_atencion_en_recurso()
                elif votante.estado in ("Finalizado", "Abandonó", "Evacuado"):
                    votante.vivo = False
                    if vid not in self.removed_ids:
                        self.removed_ids.append(vid)

        # Procesar eventos externos reportados por Unity (salio_del_salon, llego_a_destino, se_atoro, se_abrio_puerta)  
        for ev in payload.get("events", []):
            if not isinstance(ev, dict):
                continue
            tipo_ev = ev.get("event") or ev.get("type") or ev.get("tipo")
            vid = str(ev.get("agent_id") or ev.get("votante_id")) if (ev.get("agent_id") is not None or ev.get("votante_id") is not None) else None 
            votante = agentes_por_id.get(vid) if vid else None
            if tipo_ev == "exited" and votante and votante.vivo and votante.estado in ESTADOS_DE_SALIDA:
                votante.vivo = False
                votante.detener()
                self.registrar_evento(
                    tipo="exited",
                    votante=votante,
                    mensaje=f"Votante {votante.unique_id:02d} salió físicamente del salón",
                )
                if vid not in self.removed_ids:
                    self.removed_ids.append(vid)

            elif tipo_ev == "arrived_at_target" and votante:
                if "target_x" in ev and [ev["target_x"], ev.get("target_y")] != votante.celda_destino:
                    continue
                votante.llego_a_destino = True
                if votante.estado.startswith("Yendo a "):
                    votante.iniciar_atencion_en_recurso()
                elif votante.estado in ("Finalizado", "Abandonó", "Evacuado"):
                    votante.vivo = False
                    if vid not in self.removed_ids:
                        self.removed_ids.append(vid)

            elif tipo_ev == "blocked_physically" and votante:
                votante.atorado = True
                self.registrar_evento(
                    tipo="blocked_physically",
                    votante=votante,
                    mensaje=f"ALERTA: Votante {votante.unique_id:02d} reporta atasco en {votante.pos}",
                )

            elif tipo_ev == "door_opened":
                self.puerta_abierta = True
                self.registrar_evento(
                    tipo="door_opened",
                    votante=votante,
                    mensaje="Se abrió la puerta de acceso a la casilla",
                )

    # =========================================================================
    # FASE 2 DEL /sync: AVANZAR UN MINUTO SIMULADO (model.step())
    # =========================================================================

    def step(self) -> None:
        """Actualiza el estado periódico durante el minuto que avanza Mesa."""
        self.current_step += 1
        self._actualizar_navegacion_filas()
        self.datacollector.collect(self)
        self._actualizar_cierre()

    @property
    def done(self) -> bool:
        return self.resultado_prep is not None

    def solicitar_cierre(self, motivo: str) -> None:
        """Cierra la admisión y deja que los votantes admitidos terminen."""
        if motivo not in ("end_of_day", "unsafe"):
            raise ValueError(f"Motivo de cierre desconocido: {motivo!r}")
        if self.motivo_cierre is not None:
            return
        # Cerramos la entrada y dejamos que terminen los que ya están formados
        self.motivo_cierre = motivo
        for votante in self.votantes:
            if votante.estado == "En camino" and votante.vivo:
                if votante.evento_pendiente is not None:
                    votante.evento_pendiente.cancel()
                    votante.evento_pendiente = None
                votante.vivo = False
                self.removed_ids.append(str(votante.unique_id))
        self._emitir_evento_electoral("polls_closed", reason=motivo)

    def _emitir_evento_electoral(self, evento: str, **campos: str | int | bool) -> None:
        payload = {"event": evento, "t": self.time, **campos}
        self.eventos_minuto.append(payload)
        self.historial_unity.append(payload)

    def _actualizar_cierre(self) -> None:
        if self.done:
            return
        if self.motivo_cierre is None:
            sin_llegadas = not any(v.vivo and v.estado == "En camino" for v in self.votantes)
            if sin_llegadas or (self.minuto_cierre is not None and self.time >= self.minuto_cierre):
                self.solicitar_cierre("end_of_day")
        # Cuando sale la última persona contamos las boletas que quedaron en las urnas
        if self.motivo_cierre is None or any(v.vivo for v in self.votantes):
            return
        if self.acta is None:
            # Contamos las boletas que quedaron en la urna después del robo
            tally = self.obtener_tally()
            if tally["deposited"] + self.votos_robados != self.obtener_estadisticas()["finalizados"]:
                raise RuntimeError("Escrutinio inconsistente con los depósitos históricos.")
            # Guardamos los resultados en el acta y mostramos el desglose al terminar
            self.acta = ActaElectoral(
                urnas=tuple(f"C{urna.id}" for urna in self.casillas),
                por_candidato=tuple(tally["by_candidate"].items()),
                nulos=tally["null_votes"], robados=self.votos_robados,
                motivo=self.motivo_cierre, minuto=self.time,
            )
            if self._evento_sismo is not None:
                self._evento_sismo.cancel()
            # Mandamos el acta al PREP simulado cuando ya está listo el conteo
            self.siguiente_prep = self.time
        if self.siguiente_prep is not None and self.time >= self.siguiente_prep:
            self._transmitir_prep()

    def _transmitir_prep(self) -> None:
        if self.acta is None or self.done:
            return
        self.intentos_prep += 1
        ok = self.random.random() < PREP_SUCCESS_PROBABILITY
        self._emitir_evento_electoral("prep_transmitted", ok=ok, attempt=self.intentos_prep)
        # Terminamos cuando se recibe el acta o se acaban los tres intentos
        if ok or self.intentos_prep >= PREP_MAX_ATTEMPTS:
            self.resultado_prep = ok
            self.siguiente_prep = None
        else:
            # Si falla el envío esperamos un minuto y volvemos a mandar la misma acta
            self.siguiente_prep = self.time + PREP_RETRY_DELAY_STEPS

    def _intentar_robo_boletas(self) -> None:
        if self.votos_robados or not self.puerta_abierta or self._votacion_suspendida:
            return
        if not any(v.vivo and v.estado not in ("Finalizado", "Abandonó", "Evacuado") for v in self.votantes):
            return

        urnas = [urna for urna in self.casillas if urna.depositados >= MIN_BALLOTS_IN_URN]
        # Si la urna está vacía todavía no hay nada que robar
        if not urnas:
            return

        urna = self.random.choice(urnas)
        # Aunque roben la boleta el votante sigue contando como finalizado
        self.votos_robados = urna.sustraer_boletas(self.random)
        self.registrar_evento(
            tipo="ballots_stolen",
            votante=None,
            station_id=f"C{urna.id}",
            votes_lost=self.votos_robados,
            mensaje=f"ALERTA: se sustrajeron {self.votos_robados} boletas de la urna {urna.id}",
        )

    def _costo_celda(self, celda: list[int]) -> float:
        clave = f"{celda[0]},{celda[1]}"
        return float(self.crowd_costs.get(clave, 0.0))

    def _actualizar_navegacion_filas(self) -> None:
        # 1. Verificar timeout de traslado (5 minutos)
        for v in list(self.votantes):
            if v.vivo and v.estado in ESTADOS_DE_SALIDA:
                v.pasos_en_transito += 1
                if v.llego_a_destino or v.pasos_en_transito >= self.arrival_timeout_steps:
                    v.vivo = False
                    self.removed_ids.append(str(v.unique_id))
            elif v.vivo and v.estado.startswith("Yendo a "):
                v.pasos_en_transito += 1
                if v.pasos_en_transito >= self.arrival_timeout_steps:
                    v.pos = list(v.celda_destino)
                    v.llego_a_destino = True
                    v.iniciar_atencion_en_recurso()
        """Actualiza celdas destino de quienes esperan en fila y aplica 'hold' si hay congestión."""
        filas_config = [
            (self.fila_verificacion, self.mapa_celdas["fila_verificacion"]),
            (self.fila_mampara, self.mapa_celdas["fila_mampara"]),
            (self.fila_casilla, self.mapa_celdas["fila_casilla"]),
        ]

        for cola, puntos_fila in filas_config:
            for idx, votante in enumerate(cola):
                punto = puntos_fila[min(idx, len(puntos_fila) - 1)]
                votante.mover_a(punto)

        for v in self.votantes:
            if not v.vivo:
                continue
            if not self.puerta_abierta and v.estado == "En camino":
                v.detener()
                continue
            if not self._costos_unity and v.orden == "move" and self._costo_celda(v.celda_destino) >= self.umbral_congestion:
                v.detener()



    # --- Asignación de recursos ---

    def _elegir_recurso_menos_congestionado(self, disponibles: list[int], celdas_recurso: list[list[int]]) -> int:
        return min(disponibles, key=lambda idx: self._costo_celda(celdas_recurso[idx]))
    
    # Los funcionarios libres llaman a la fila; primero el de la mesa menos congestionada
    def asignar_verificadores(self) -> None:
        libres = [f.estacion for f in self.funcionarios if f.libre]
        while libres and self.fila_verificacion:
            idx = self._elegir_recurso_menos_congestionado(libres, self.mapa_celdas["verificadores"])
            libres.remove(idx)
            self.funcionarios[idx].llamar_siguiente()

    #  Asignación de mamparas
    def asignar_mamparas(self) -> None:
        libres = [i for i, disp in enumerate(self.mamparas) if disp]
        while libres and self.fila_mampara:
            idx = self._elegir_recurso_menos_congestionado(libres, self.mapa_celdas["mamparas"])
            libres.remove(idx)

            votante = self.fila_mampara.popleft()
            self.mamparas[idx] = False
            votante.recurso_asignado = idx
            votante.duracion_pendiente = self.random.randint(3, 9)
            votante.estado = "Yendo a mampara"
            votante.mover_a(self.mapa_celdas["mamparas"][idx])

            if votante.llego_a_destino:
                votante.iniciar_atencion_en_recurso()

    # asignación de casillas, similar a la asignación de verificadores y mamparas
    def asignar_casillas(self) -> None:
        libres = [i for i, urna in enumerate(self.casillas) if urna.disponible]
        while libres and self.fila_casilla:
            idx = self._elegir_recurso_menos_congestionado(libres, self.mapa_celdas["casillas"])
            libres.remove(idx)

            votante = self.fila_casilla.popleft()
            self.casillas[idx].disponible = False
            votante.recurso_asignado = idx
            votante.duracion_pendiente = self.random.randint(1, 3)
            votante.estado = "Yendo a casilla"
            votante.mover_a(self.mapa_celdas["casillas"][idx])

            if votante.llego_a_destino:
                votante.iniciar_atencion_en_recurso()

    # --- Evento externo: Terremoto ---

    def evento_terremoto(self) -> None:
        self._votacion_suspendida = True
        print(f"{self.time:5.1f} | ALERTA: TERREMOTO")
        print("        La casilla se evacúa y la votación se detiene.")

        # Evacuar a quienes están dentro de la casilla usando AgentSet.select()
        # select() devuelve un nuevo AgentSet con los agentes que cumplen la condición, en este caso, los votantes que no están "En camino", "Finalizado" o "Abandonó"
        en_sitio = self.votantes.select(
            lambda v: v.vivo and v.estado not in ["En camino", "Finalizado", "Abandonó"]
        )
        # Evacuar a los votantes en el sitio, cambiando su estado a "Evacuado", registrando la hora de salida y liberando cualquier recurso asignado
        for v in en_sitio:
            estado_anterior = v.estado
            v.estado = "Evacuado"
            v.salida = self.time
            v.recurso_asignado = None
            v.funcionario = None
            print(f"        Votante {v.unique_id:02d} evacuado (Estaba: {estado_anterior})")
            v.mover_a(self.mapa_celdas["salida"])  # Ordena al votante moverse a la salida

        # Cancelar todos los eventos futuros (incluyendo llegadas de quienes venían en camino)
        for v in self.votantes:
            if v.evento_pendiente is not None:
                v.evento_pendiente.cancel()
                v.evento_pendiente = None
            if v.estado == "En camino":
                v.vivo = False
                self.removed_ids.append(str(v.unique_id))

        # Limpiar filas y liberar recursos
        self.fila_verificacion.clear()
        self.fila_mampara.clear()
        self.fila_casilla.clear()
        for funcionario in self.funcionarios:
            funcionario.evacuar()
        self.mamparas = [True] * len(self.mamparas)
        for c in self.casillas:
            c.disponible = True

        # Registrar el evento de terremoto en el historial para Unity
        self.registrar_evento(
            tipo="external_event",
            votante=None,
            subtipo="earthquake",
            mensaje="ALERTA: TERREMOTO - Evacuación total de la casilla",
        )
        for v in en_sitio:
            self.registrar_evento(
                tipo="evacuated",
                votante=v,
                mensaje=f"Votante {v.unique_id:02d} evacuado",
            )
        # El flujo de sismo actual cancela definitivamente los eventos de votación.
        self.solicitar_cierre("unsafe")

    # --- Telemetría y puente hacia Unity ---

    def registrar_evento( # Registra un evento en el historial para Unity y en el DataCollector de Mesa
            # el datacollector de mesa es para poder graficar y analizar los datos en Python,
            # mientras que el historial para Unity es para enviar los datos a Unity y poder visualizarlos en tiempo real
        self,
        tipo: str,
        votante: Votante | None,
        mensaje: str,
        station_id: str | None = None,
        subtipo: str | None = None,
        votes_lost: int | None = None,
        reason: str | None = None,
    ) -> None:
        print(f"[Min {self.time:4.0f}] {mensaje}")
        payload = {
            "event": tipo,
            "t": self.time,
            "tiempo": self.time,
            "tipo": tipo,
            "agent_id": str(votante.unique_id) if votante else None,
            "station_id": station_id,
            "mensaje": mensaje,
        }
        if subtipo:
            payload["subtype"] = subtipo
            payload["type"] = subtipo
        if reason is not None:
            payload["reason"] = reason
        if votes_lost is not None:
            payload = {"event": tipo, "t": self.time, "station_id": station_id, "votes_lost": votes_lost}
        self.eventos_minuto.append(payload)
        self.historial_unity.append(payload)

    def obtener_tally(self) -> dict:
        if self.acta is not None:
            return self.acta.tally(self.done)
        by_candidate = {c: 0 for c in self.candidatos}
        for urna in self.casillas:
            for candidato, cantidad in urna.votos.items():
                by_candidate[candidato] += cantidad

        total_validos = sum(by_candidate.values())
        null_votes = sum(urna.votos_nulos for urna in self.casillas)

        return {
            "closed": False,
            "deposited": total_validos + null_votes,
            "valid": total_validos,
            "null_votes": null_votes,
            "by_candidate": by_candidate,
        }

    def obtener_estadisticas(self) -> dict:
        # Sacamos el tiempo promedio solo de quienes terminaron de votar
        grupos = dict(self.votantes.groupby("estado"))
        finalizados = grupos.get("Finalizado", [])
        abandonaron = grupos.get("Abandonó", [])
        evacuados = grupos.get("Evacuado", [])
        en_camino = grupos.get("En camino", [])

        tiempo_total = sum(v.salida - v.llegada for v in finalizados)
        promedio = round(tiempo_total / len(finalizados), 2) if finalizados else 0.0

        return {
            "total_votantes": self.num_votantes,
            "finalizados": len(finalizados),
            "abandonaron": len(abandonaron),
            "evacuados": len(evacuados),
            "en_camino": len(en_camino),
            "tiempo_promedio_min": promedio,
            "voted": self.obtener_tally()["deposited"],
            "total_agents": self.num_votantes,
            "outcomes": {
                "finished": len(finalizados), "abandoned": len(abandonaron),
                "evacuated": len(evacuados), "not_arrived": len(en_camino),
            },
        }

    def generar_respuesta_sync(self, *, unity: bool = False) -> dict:
        """Genera el payload exacto que devuelve POST /sync a Unity."""
        agentes_vivos = []
        for v in self.votantes:
            if not v.vivo or (unity and v.estado == "En camino"):
                continue
            agentes_vivos.append({
                "id": str(v.unique_id),
                "state": ESTADOS_UNITY.get(v.estado, "en_route"),
                "command": v.orden,
                "target_x": v.celda_destino[0],
                "target_y": v.celda_destino[1],
                "path": [],
                "age": v.edad,
                "priority": v.prioridad,
            })

        tally = self.obtener_tally()
        if not tally["closed"]:
            tally = {"deposited": tally["deposited"], "closed": False}
        stats = self.obtener_estadisticas()
        stats["by_state"] = dict(Counter(agente["state"] for agente in agentes_vivos))
        if self.done:
            stats["avg_minutes"] = stats["tiempo_promedio_min"]
        respuesta = {
            "api_version": "1.1",
            "step": self.current_step,
            "simulated_time": self.time,
            "sim_time": self.time,
            "done": self.done,
            "agents": agentes_vivos,
            "removed": list(self.removed_ids),
            "events": list(self.eventos_minuto),
            "tally": tally,
            "stats": stats,
        }
        self.ultima_respuesta_sync = respuesta
        return respuesta

    def imprimir_resumen(self) -> None: # Imprime un resumen de la simulación, incluyendo estadísticas de votantes, resultados y conteo de votos por casilla
        grupos = dict(self.votantes.groupby("estado")) # Agrupa los agentes por su estado actual, 
        # lo que crea un diccionario donde la clave es el estado y el valor es una lista de agentes en ese estado

        finalizados = grupos.get("Finalizado", []) # Obtiene la lista de votantes que finalizaron, si no hay ninguno, devuelve una lista vacía
        abandonaron = grupos.get("Abandonó", [])
        evacuados = grupos.get("Evacuado", [])
        no_llegaron = grupos.get("En camino", [])

        print("\nESTADÍSTICAS DE VOTANTES") 
        print(f"Total de votantes: {self.num_votantes}") 
        print(f"Votantes que finalizaron: {len(finalizados)}")
        print(f"Votantes que abandonaron: {len(abandonaron)}")
        print(f"Votantes evacuados: {len(evacuados)}")
        print(f"Votantes que no llegaron: {len(no_llegaron)}")

        print("\nFUNCIONARIOS DE VERIFICACIÓN")
        for f in self.funcionarios:
            print(f"  {f.station_id}: {f.atendidos} aceptados, {f.rechazados} rechazados (estado: {f.estado})")

        tiempo_total = sum(v.salida - v.llegada for v in finalizados) # Calcula el tiempo total que tardaron los votantes en finalizar, 
        # sumando la diferencia entre la hora de salida y la hora de llegada para cada votante que finalizó

        promedio = (tiempo_total / len(finalizados)) if finalizados else 0.0 # Calcula el tiempo promedio que tardaron los votantes en finalizar, 
        # dividiendo el tiempo total entre el número de votantes que finalizaron

        print("\nRESULTADOS")
        print(f"Votantes Atendidos: {len(finalizados)}")
        print(f"Tiempo Promedio: {promedio:.2f} minutos")

        print("\nCONTEO DE VOTOS POR CASILLA")
        conteo_total = {c: 0 for c in self.candidatos} # Inicializa un diccionario para llevar el conteo total de votos por candidato, con cada candidato como clave y 0 como valor inicial
        
        # Imprime el conteo de votos por casilla y actualiza el conteo total
        for urna in self.casillas: 
            print(f"Casilla {urna.id}:")
            for candidato, cantidad in urna.votos.items():
                print(f"  {candidato}: {cantidad} votos")
                conteo_total[candidato] += cantidad

        # Calcula el total de votos válidos y nulos
        total_validos = sum(conteo_total.values())
        votos_nulos = sum(urna.votos_nulos for urna in self.casillas)

        # Imprime el resultado general, incluyendo el porcentaje de votos por candidato y el total de votos válidos y nulos
        print("\nRESULTADO GENERAL")
        for candidato, cantidad in conteo_total.items():
            porcentaje = (cantidad / total_validos * 100) if total_validos > 0 else 0.0
            print(f"  {candidato}: {cantidad} votos ({porcentaje:.1f}%)")
        print(f"\nTotal de votos válidos: {total_validos}")
        print(f"Total de votos nulos: {votos_nulos}")
        print(f"Total de votos depositados: {total_validos + votos_nulos} de {self.num_votantes} votantes")


if __name__ == "__main__":
    # Configuración del modelo y ejecución de la simulación
    modelo = ProcesoElectoralModel(num_votantes=5, rng=None) # rng funciona como la semilla si es 42, queda fija la simulación, si es None, es aleatoria; Ayuda para unity el tenerlo
    modelo.run_until(120)  # Avanza el reloj DEVS ejecutando los eventos programados
    modelo.imprimir_resumen()

    # Ejemplo de salida JSON lista para consumirse desde Unity
    print("\nMUESTRA DE TELEMETRÍA JSON PARA UNITY:")
    print(json.dumps(modelo.historial_unity[:3], indent=2, ensure_ascii=False))
