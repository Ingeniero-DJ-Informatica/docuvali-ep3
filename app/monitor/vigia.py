"""Vigía de disponibilidad de DocuVali.

Cada 60 segundos revisa que la API responda en /health y cuántos mensajes hay
en las colas de RabbitMQ, y lo publica en CloudWatch:
  Disponibilidad (1 = arriba, 0 = caída), LatenciaHealthMs,
  MensajesEnCola y MensajesEnFallidos.
Con esas métricas, las alarmas de CloudWatch avisan si el sistema se cae o si
la cola se acumula.
"""
import logging
import os
import time
import urllib.request

from app.common.monitoreo import metricas

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("docuvali.vigia")
URL_HEALTH = os.environ.get("VIGIA_URL", "http://api:8000/health")
INTERVALO = int(os.environ.get("VIGIA_INTERVALO", "60"))


def revisar_api(url=URL_HEALTH):
    """Devuelve (arriba, ms)."""
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            arriba = r.status == 200
    except Exception:
        arriba = False
    return arriba, round((time.perf_counter() - t0) * 1000, 1)


def una_vuelta(m, broker=None, url=URL_HEALTH):
    arriba, ms = revisar_api(url)
    m.registrar("Disponibilidad", 1 if arriba else 0)
    if arriba:
        m.registrar("LatenciaHealthMs", ms)
    if broker is not None:
        estado = broker.estado()
        if estado.get("conectado"):
            m.registrar("MensajesEnCola", estado["en_cola"])
            m.registrar("MensajesEnFallidos", estado["fallidos"])
    m.publicar()
    log.info("api_arriba=%s ms=%s", arriba, ms)
    return arriba


def main():
    from app.common.broker import RabbitBroker
    m = metricas("vigia")
    broker = RabbitBroker()
    while True:
        try:
            una_vuelta(m, broker)
        except Exception as e:
            log.warning("vuelta fallida: %s", e)
        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
