"""Pruebas del monitoreo (métricas de CloudWatch y vigía de disponibilidad)."""
import importlib.util
import os

from app.common.monitoreo import Metricas, metricas
from app.monitor.vigia import una_vuelta
from tests.conftest import CLAVE, RAIZ


class ClienteFalso:
    def __init__(self):
        self.llamadas = []

    def put_metric_data(self, Namespace, MetricData):
        self.llamadas.append((Namespace, MetricData))


class BrokerFalso:
    def estado(self):
        return {"conectado": True, "en_cola": 3, "fallidos": 1}


def test_metricas_se_agrupan_en_un_lote():
    cliente = ClienteFalso()
    m = Metricas("api", cliente=cliente, activo=True)
    m._hilo = object()                     # sin hilo de fondo en la prueba
    for ms in (10, 10, 30):
        m.registrar("LatenciaApiMs", ms)
    m.registrar("Solicitudes")
    m.publicar()
    ns, datos = cliente.llamadas[0]
    lat = next(d for d in datos if d["MetricName"] == "LatenciaApiMs")
    assert ns == "DocuVali"
    assert dict(zip(lat["Values"], lat["Counts"])) == {10.0: 2.0, 30.0: 1.0}
    assert lat["Unit"] == "Milliseconds" and lat["Dimensions"][0]["Value"] == "api"
    assert m.pendientes() == {}            # se vacía después de publicar


def test_monitoreo_apagado_no_llama_a_aws():
    cliente = ClienteFalso()
    m = Metricas("api", cliente=cliente, activo=False)
    m.registrar("Solicitudes")
    assert m.publicar() == 1 and cliente.llamadas == []


def test_error_de_cloudwatch_no_bota_el_servicio():
    class ClienteRoto:
        def put_metric_data(self, **_):
            raise RuntimeError("sin permisos")
    m = Metricas("api", cliente=ClienteRoto(), activo=True)
    m._hilo = object()
    m.registrar("Solicitudes")
    m.publicar()                           # no lanza excepción


def test_api_registra_solicitudes_errores_y_latencia(sistema, doc_limpio):
    cliente, _, _ = sistema
    m = metricas("api")
    m.armar_lote()                         # parte de cero
    assert cliente.post("/api/v1/predicciones", json=doc_limpio, headers=CLAVE).status_code == 200
    assert cliente.post("/api/v1/predicciones", json=doc_limpio).status_code == 401
    p = m.pendientes()
    assert sum(p["Solicitudes"].values()) == 2
    assert sum(p["Errores4xx"].values()) == 1
    assert sum(p["LatenciaApiMs"].values()) == 2


def test_worker_registra_decision_y_tiempos(sistema, doc_dudoso):
    cliente, _, _ = sistema
    m = metricas("worker")
    m.armar_lote()
    assert cliente.post("/api/v1/documentos/estructurado", json=doc_dudoso, headers=CLAVE).status_code == 202
    p = m.pendientes()
    assert sum(p["DocumentosProcesados"].values()) == 1
    assert sum(p["RevisionHumana"].values()) == 1
    assert "TiempoTotalMs" in p


def test_vigia_marca_api_caida_y_lee_la_cola():
    cliente = ClienteFalso()
    m = Metricas("vigia", cliente=cliente, activo=True)
    m._hilo = object()
    assert una_vuelta(m, BrokerFalso(), url="http://127.0.0.1:9/health") is False
    datos = {d["MetricName"]: d for d in cliente.llamadas[0][1]}
    assert datos["Disponibilidad"]["Values"] == [0.0]
    assert datos["MensajesEnCola"]["Values"] == [3.0]
    assert datos["MensajesEnFallidos"]["Values"] == [1.0]


def test_dashboard_y_alarmas_de_cloudwatch():
    ruta = os.path.join(RAIZ, "deploy", "cloudwatch_monitoreo.py")
    spec = importlib.util.spec_from_file_location("cw", ruta)
    cw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cw)
    tablero = cw.armar_dashboard("i-123")
    assert len(tablero["widgets"]) >= 8
    nombres = {a["AlarmName"] for a in cw.alarmas("i-123", [])}
    assert {"DocuVali-API-caida", "DocuVali-Errores-5xx", "DocuVali-Latencia-p95"} <= nombres
