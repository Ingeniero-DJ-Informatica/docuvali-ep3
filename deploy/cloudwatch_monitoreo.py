"""Crea el dashboard "DocuVali" y las alarmas de CloudWatch.

Uso (en la terminal del notebook de SageMaker o en cualquier lugar con permisos de AWS):
    python deploy/cloudwatch_monitoreo.py                 # detecta la instancia EC2 sola
    python deploy/cloudwatch_monitoreo.py --correo tu@correo.cl   # además avisa por correo (SNS)
    python deploy/cloudwatch_monitoreo.py --borrar        # elimina dashboard y alarmas
"""
import argparse
import json

import boto3

REGION = "us-east-1"
NS = "DocuVali"
ENDPOINT = "docuvali-endpoint"
DASHBOARD = "DocuVali"


def instancia_ec2(ec2):
    """La instancia EC2 en ejecución (prefiere la que tenga 'docuvali' en el nombre)."""
    res = ec2.describe_instances(Filters=[{"Name": "instance-state-name", "Values": ["running"]}])
    instancias = [i for r in res["Reservations"] for i in r["Instances"]]
    if not instancias:
        return None
    def nombre(i):
        return next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), "")
    instancias.sort(key=lambda i: "docuvali" not in nombre(i).lower())
    return instancias[0]["InstanceId"]


def m(nombre, servicio, stat="Sum", etiqueta=None, **extra):
    opciones = {"stat": stat, "label": etiqueta or nombre, **extra}
    return [NS, nombre, "Servicio", servicio, opciones]


def widget(titulo, metricas, x, y, w=8, h=6, periodo=60, vista="timeSeries", **extra):
    return {"type": "metric", "x": x, "y": y, "width": w, "height": h,
            "properties": {"title": titulo, "metrics": metricas, "region": REGION, "period": periodo,
                           "view": vista, **extra}}


def armar_dashboard(id_ec2):
    w = [
        {"type": "text", "x": 0, "y": 0, "width": 24, "height": 2, "properties": {"markdown":
            "# DocuVali · monitoreo en producción\nDisponibilidad, uso, errores y latencia de la API · "
            "documentos procesados y decisiones del modelo · cola de RabbitMQ · endpoint de SageMaker · servidor EC2"}},
        widget("Disponibilidad de la API (1 = arriba)", [m("Disponibilidad", "vigia", "Minimum", "Disponible")],
               0, 2, vista="singleValue", w=6, h=4),
        widget("Solicitudes y errores por minuto", [m("Solicitudes", "api"), m("Errores4xx", "api"),
               m("Errores5xx", "api", color="#d62728")], 6, 2, w=9, h=4),
        widget("Latencia de la API (ms)", [m("LatenciaApiMs", "api", "p50", "p50"),
               m("LatenciaApiMs", "api", "p95", "p95")], 15, 2, w=9, h=4),
        widget("Documentos procesados y decisión del modelo", [m("DocumentosProcesados", "worker", etiqueta="Procesados"),
               m("AprobadoAutomatico", "worker", etiqueta="Aprobados solos"),
               m("RevisionHumana", "worker", etiqueta="A revisión humana")], 0, 6, periodo=300),
        widget("Tiempo de procesamiento por documento (ms)", [m("TiempoTotalMs", "worker", "p50", "Total p50"),
               m("TiempoTotalMs", "worker", "p95", "Total p95"), m("TiempoOcrMs", "worker", "p50", "Textract p50"),
               m("TiempoModeloMs", "worker", "p50", "Modelo p50")], 8, 6, periodo=300),
        widget("Cola de RabbitMQ", [m("MensajesEnCola", "vigia", "Maximum", "En cola"),
               m("MensajesEnFallidos", "vigia", "Maximum", "En fallidos (DLQ)"),
               m("ErroresProcesamiento", "worker", etiqueta="Errores al procesar")], 16, 6),
        widget("SageMaker: invocaciones y latencia del modelo", [
               ["AWS/SageMaker", "Invocations", "EndpointName", ENDPOINT, "VariantName", "AllTraffic",
                {"stat": "Sum", "label": "Invocaciones"}],
               ["AWS/SageMaker", "ModelLatency", "EndpointName", ENDPOINT, "VariantName", "AllTraffic",
                {"stat": "p95", "label": "Latencia p95 (µs)", "yAxis": "right"}]], 0, 12, w=12, periodo=300),
    ]
    if id_ec2:
        w.append(widget("Servidor EC2: CPU (%)", [["AWS/EC2", "CPUUtilization", "InstanceId", id_ec2,
                        {"stat": "Average", "label": "CPU"}]], 12, 12, w=12, periodo=300))
    return {"widgets": w}


def alarmas(id_ec2, acciones):
    base = {"Namespace": NS, "ActionsEnabled": bool(acciones), "AlarmActions": acciones, "OKActions": acciones}
    lista = [
        dict(base, AlarmName="DocuVali-API-caida", AlarmDescription="La API no responde en /health",
             MetricName="Disponibilidad", Dimensions=[{"Name": "Servicio", "Value": "vigia"}], Statistic="Minimum",
             Period=60, EvaluationPeriods=2, Threshold=1, ComparisonOperator="LessThanThreshold",
             TreatMissingData="breaching"),
        dict(base, AlarmName="DocuVali-Errores-5xx", AlarmDescription="Más de 5 errores 5xx en 5 minutos",
             MetricName="Errores5xx", Dimensions=[{"Name": "Servicio", "Value": "api"}], Statistic="Sum",
             Period=300, EvaluationPeriods=1, Threshold=5, ComparisonOperator="GreaterThanThreshold",
             TreatMissingData="notBreaching"),
        dict(base, AlarmName="DocuVali-Latencia-p95", AlarmDescription="La API tarda más de 1,5 s (p95)",
             MetricName="LatenciaApiMs", Dimensions=[{"Name": "Servicio", "Value": "api"}], ExtendedStatistic="p95",
             Period=300, EvaluationPeriods=1, Threshold=1500, ComparisonOperator="GreaterThanThreshold",
             TreatMissingData="notBreaching"),
        dict(base, AlarmName="DocuVali-Cola-acumulada", AlarmDescription="Más de 100 documentos esperando en la cola",
             MetricName="MensajesEnCola", Dimensions=[{"Name": "Servicio", "Value": "vigia"}], Statistic="Maximum",
             Period=60, EvaluationPeriods=5, Threshold=100, ComparisonOperator="GreaterThanThreshold",
             TreatMissingData="notBreaching"),
        dict(base, AlarmName="DocuVali-Documentos-fallidos", AlarmDescription="Hay documentos en la cola de fallidos",
             MetricName="MensajesEnFallidos", Dimensions=[{"Name": "Servicio", "Value": "vigia"}], Statistic="Maximum",
             Period=60, EvaluationPeriods=1, Threshold=0, ComparisonOperator="GreaterThanThreshold",
             TreatMissingData="notBreaching"),
    ]
    if id_ec2:
        lista.append(dict(base, Namespace="AWS/EC2", AlarmName="DocuVali-EC2-CPU-alta",
                          AlarmDescription="CPU del servidor sobre 80% por 10 minutos", MetricName="CPUUtilization",
                          Dimensions=[{"Name": "InstanceId", "Value": id_ec2}], Statistic="Average", Period=300,
                          EvaluationPeriods=2, Threshold=80, ComparisonOperator="GreaterThanThreshold",
                          TreatMissingData="notBreaching"))
    return lista


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--correo", help="correo que recibe las alarmas (hay que confirmar el correo de AWS)")
    ap.add_argument("--instancia", help="id de la instancia EC2 (si no, se detecta sola)")
    ap.add_argument("--borrar", action="store_true")
    a = ap.parse_args()
    cw = boto3.client("cloudwatch", region_name=REGION)
    id_ec2 = a.instancia or instancia_ec2(boto3.client("ec2", region_name=REGION))
    nombres = [x["AlarmName"] for x in alarmas(id_ec2, [])]

    if a.borrar:
        cw.delete_dashboards(DashboardNames=[DASHBOARD])
        cw.delete_alarms(AlarmNames=nombres)
        print("Dashboard y alarmas eliminados.")
        return

    acciones = []
    if a.correo:
        sns = boto3.client("sns", region_name=REGION)
        tema = sns.create_topic(Name="docuvali-alarmas")["TopicArn"]
        sns.subscribe(TopicArn=tema, Protocol="email", Endpoint=a.correo)
        acciones = [tema]
        print(f"Revisa tu correo {a.correo} y confirma la suscripción de AWS.")

    cw.put_dashboard(DashboardName=DASHBOARD, DashboardBody=json.dumps(armar_dashboard(id_ec2)))
    for alarma in alarmas(id_ec2, acciones):
        cw.put_metric_alarm(**alarma)
    print(f"Instancia EC2: {id_ec2 or 'no encontrada'}")
    print(f"Dashboard creado: https://{REGION}.console.aws.amazon.com/cloudwatch/home?region={REGION}#dashboards/dashboard/{DASHBOARD}")
    print(f"Alarmas creadas ({len(nombres)}): " + ", ".join(nombres))


if __name__ == "__main__":
    main()
