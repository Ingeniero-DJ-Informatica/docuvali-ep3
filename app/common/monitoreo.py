"""Métricas propias de DocuVali en Amazon CloudWatch (namespace "DocuVali").

Cada proceso (API, worker, vigía) junta sus métricas en memoria y las envía
juntas cada 60 segundos con PutMetricData. Así no se llama a AWS en cada
solicitud y la latencia de la API no cambia.

Se activa con METRICAS_CLOUDWATCH=1 (en AWS). En local y en las pruebas queda
apagado y solo se guardan en memoria.
"""
import logging
import threading
import time
from collections import Counter, defaultdict

from app.common import config

log = logging.getLogger("docuvali.monitoreo")
NAMESPACE = "DocuVali"

# nombre de la métrica -> unidad de CloudWatch
UNIDADES = {
    "Solicitudes": "Count", "Errores4xx": "Count", "Errores5xx": "Count", "LatenciaApiMs": "Milliseconds",
    "DocumentosProcesados": "Count", "RevisionHumana": "Count", "AprobadoAutomatico": "Count",
    "ErroresProcesamiento": "Count", "DocumentosFallidos": "Count",
    "TiempoTotalMs": "Milliseconds", "TiempoOcrMs": "Milliseconds", "TiempoModeloMs": "Milliseconds",
    "Disponibilidad": "Count", "LatenciaHealthMs": "Milliseconds",
    "MensajesEnCola": "Count", "MensajesEnFallidos": "Count",
}


class Metricas:
    """Acumula valores por métrica y los publica en lotes."""

    def __init__(self, servicio, cliente=None, activo=None, intervalo=60):
        self.servicio = servicio
        self.activo = config.METRICAS_CLOUDWATCH if activo is None else activo
        self.intervalo = intervalo
        self._cliente = cliente
        self._datos = defaultdict(Counter)      # métrica -> {valor: veces}
        self._lock = threading.Lock()
        self._hilo = None

    # ---------- registrar ----------
    def registrar(self, nombre, valor=1.0):
        if nombre not in UNIDADES:
            raise ValueError(f"métrica desconocida: {nombre}")
        with self._lock:
            self._datos[nombre][round(float(valor), 1)] += 1
        self._iniciar()

    def pendientes(self):
        with self._lock:
            return {k: dict(v) for k, v in self._datos.items()}

    # ---------- publicar ----------
    def armar_lote(self):
        """Convierte lo acumulado en MetricData (Values + Counts permite calcular p95 en CloudWatch)."""
        with self._lock:
            datos, self._datos = self._datos, defaultdict(Counter)
        lote = []
        for nombre, valores in datos.items():
            pares = list(valores.items())
            for i in range(0, len(pares), 150):   # límite de CloudWatch: 150 valores por dato
                trozo = pares[i:i + 150]
                lote.append({"MetricName": nombre, "Unit": UNIDADES[nombre],
                             "Dimensions": [{"Name": "Servicio", "Value": self.servicio}],
                             "Values": [v for v, _ in trozo], "Counts": [float(c) for _, c in trozo]})
        return lote

    def publicar(self):
        lote = self.armar_lote()
        if not lote or not self.activo:
            return len(lote)
        try:
            cliente = self._cliente or self._crear_cliente()
            for i in range(0, len(lote), 20):     # hasta 20 métricas por llamada
                cliente.put_metric_data(Namespace=NAMESPACE, MetricData=lote[i:i + 20])
        except Exception as e:                    # el monitoreo nunca debe botar el servicio
            log.warning("no se pudieron enviar métricas a CloudWatch: %s", e)
        return len(lote)

    def _crear_cliente(self):
        import boto3
        self._cliente = boto3.client("cloudwatch", region_name=config.AWS_REGION)
        return self._cliente

    def _iniciar(self):
        if not self.activo or self._hilo is not None:
            return
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="metricas-cloudwatch")
        self._hilo.start()

    def _bucle(self):
        while True:
            time.sleep(self.intervalo)
            self.publicar()


_instancias = {}


def metricas(servicio):
    """Una instancia por servicio dentro de cada proceso."""
    if servicio not in _instancias:
        _instancias[servicio] = Metricas(servicio)
    return _instancias[servicio]
