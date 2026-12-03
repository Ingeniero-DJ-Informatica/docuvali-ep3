# DocuVali · ITY1102 (versión final EFT)

[![CI-CD DocuVali](https://github.com/Ingeniero-DJ-Informatica/docuvali-ep3/actions/workflows/ci-cd.yml/badge.svg)](https://github.com/Ingeniero-DJ-Informatica/docuvali-ep3/actions/workflows/ci-cd.yml)

Sistema de IA que **extrae y valida documentos tributarios chilenos** (facturas, boletas y notas de crédito) y decide, con una explicación, si cada documento se **aprueba automáticamente** o va a **revisión humana**.

Autor: David Antonio Jorquera Rivera · Duoc UC · Arquitectura de Sistemas de IA (ITY1102)

## Arquitectura

```
Cliente (dashboard / Postman)
   │ HTTPS (TLS) + X-API-Key
   ▼
Nginx ──► API REST FastAPI ──► RabbitMQ (cola documentos.procesar + DLQ)
                │                        │
                │                        ▼
                │                 Worker(s) ──► Amazon Textract (OCR de facturas)
                │                        │──► Reglas SII (RUT módulo 11, IVA 19 %, XML DTE)
                │                        └──► Endpoint Amazon SageMaker (modelo de decisión)
                ▼                                   │
          SQLite (resultados) ◄─────────────────────┘
                ▲
Dashboard Streamlit (KPIs, explicación de cada decisión, calidad del modelo)
```

| Componente | Tecnología | Carpeta |
|---|---|---|
| API REST + Swagger | FastAPI (`/docs`) | `app/api` |
| Procesamiento asíncrono | RabbitMQ + worker Python | `app/worker`, `app/common/broker.py` |
| OCR (servicio AIaaS) | Amazon Textract `AnalyzeExpense` (en local: Tesseract) | `app/common/extractor.py` |
| Modelo | Regresión logística (scikit-learn) en Amazon SageMaker | `model/` |
| Dashboard | Streamlit | `dashboard/` |
| Despliegue | Docker Compose en EC2 + Nginx TLS | `docker-compose.yml`, `deploy/` |
| Pruebas | pytest (24 casos, testeo en 10 pasos) + Locust | `tests/`, `loadtest/` |

## Endpoints principales

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/health` | Estado (sin autenticación) |
| POST | `/api/v1/documentos` | Sube imagen/PDF (+ XML del SII opcional). Responde `202` con un ID |
| POST | `/api/v1/documentos/estructurado` | Envía variables ya extraídas a la cola |
| GET | `/api/v1/documentos/{id}` | Estado y resultado (decisión, probabilidad y razones) |
| GET | `/api/v1/documentos` | Últimos documentos |
| POST | `/api/v1/predicciones` | Predicción en tiempo real del modelo |
| GET | `/api/v1/metricas` | Indicadores para el dashboard |

Todas las rutas `/api/v1` requieren el encabezado `X-API-Key` y tienen límite de solicitudes por minuto (`429`). El dashboard (pantalla interna de los revisores) pide usuario y contraseña en Nginx (`DASHBOARD_USUARIO` / `DASHBOARD_CLAVE`); para cambiarla: `bash deploy/crear_clave_dashboard.sh`.

## Ejecutar en local (sin AWS)

```bash
cp .env.example .env            # en .env: EXTRACTOR=local, PREDICTOR=local y tu DASHBOARD_CLAVE
bash deploy/generar_certificado.sh 127.0.0.1   # también crea el usuario del dashboard
docker compose up -d --build
# Dashboard: https://localhost/dashboard/   Swagger: https://localhost/docs
```

## Desplegar en AWS Academy

1. **Modelo en SageMaker** (desde una Notebook Instance de SageMaker):
   `pip install sagemaker==2.257.7 && python deploy/sagemaker_desplegar.py`
   Entrena el modelo con un Training Job, crea el endpoint `docuvali-endpoint` y configura autoescalado (1 a 2 instancias).
2. **Servidor EC2** (Amazon Linux 2023, `t3.medium`, rol `LabInstanceProfile`, puertos 22/80/443):
   `git clone <este repo> && cd docuvali-ep3 && bash deploy/ec2_instalar.sh`
3. **Monitoreo en CloudWatch** (desde la misma Notebook Instance): `python deploy/cloudwatch_monitoreo.py`
   Crea el dashboard `DocuVali` y 6 alarmas. Con `--correo tu@correo.cl` además avisa por correo (SNS).
4. Abrir `https://<IP-pública>/dashboard/` y `https://<IP-pública>/docs`.
5. Al terminar: `python deploy/sagemaker_eliminar.py` para no gastar crédito.

## Entrenar y probar

```bash
pip install -r requirements-dev.txt
python data/generate_dataset.py          # dataset sintético de 8.000 documentos etiquetados
python model/train.py                    # entrena, valida y exporta model.json + metrics.json
python data/generar_muestras.py          # 13 facturas y boletas de muestra (ficticias) para la demo
pytest -v                                # 31 pruebas (las de RabbitMQ requieren un RabbitMQ activo)
locust -f loadtest/locustfile.py --host http://localhost:8000 --headless -u 50 -r 10 -t 60s
```

## Pipeline CI/CD (GitHub Actions)

Archivo: `.github/workflows/ci-cd.yml`. Se ejecuta en cada push o pull request a `main`:

| Etapa | Qué hace |
|---|---|
| 1 · Build y pruebas | Instala dependencias, revisión estática con `ruff` y las 31 pruebas de `pytest` con un RabbitMQ real (contenedor de servicio). Guarda el reporte JUnit. |
| 2 · Construir imágenes | `docker build` de la imagen API/worker/vigía y del dashboard, y una prueba de humo que levanta la API y llama a `/health`. |
| 3 · Desplegar en AWS | Solo si todo pasó y es un push a `main` (o se lanza a mano con la IP): entra por SSH a la EC2, hace `git pull`, `docker compose up -d --build` y verifica `https://<IP>/health`. |

Secretos del repositorio: `EC2_HOST` (IP pública de la EC2; cambia en cada sesión de AWS Academy) y `EC2_SSH_KEY` (contenido de `labsuser.pem`). Si `EC2_HOST` está vacío, el despliegue se omite y el pipeline queda en verde.

## Monitoreo y observabilidad (Amazon CloudWatch)

- **Logs**: todos los contenedores envían sus logs a CloudWatch Logs (grupo `/docuvali/produccion`). La API registra cada solicitud en JSON (ruta, estado y ms).
- **Métricas propias** (namespace `DocuVali`, módulo `app/common/monitoreo.py`, se envían en lotes cada 60 s):
  - API: `Solicitudes`, `Errores4xx`, `Errores5xx`, `LatenciaApiMs` (p50/p95).
  - Worker: `DocumentosProcesados`, `AprobadoAutomatico`, `RevisionHumana`, `TiempoTotalMs`, `TiempoOcrMs`, `TiempoModeloMs`, `ErroresProcesamiento`, `DocumentosFallidos`.
  - Vigía (`app/monitor/vigia.py`): `Disponibilidad` (1/0 según `/health`), `LatenciaHealthMs`, `MensajesEnCola`, `MensajesEnFallidos`.
- **Métricas de AWS**: invocaciones y latencia del endpoint de SageMaker, y CPU de la EC2.
- **Dashboard** `DocuVali` y **alarmas**: API caída, más de 5 errores 5xx en 5 min, latencia p95 > 1,5 s, cola acumulada (> 100), documentos en la cola de fallidos y CPU de la EC2 > 80 %.

## Resultados del modelo (conjunto de prueba, 1.600 documentos)

| Accuracy | Precision | Recall | F1 | ROC-AUC |
|---|---|---|---|---|
| 0,829 | 0,663 | 0,778 | 0,716 | 0,895 |

## Datos

El dataset es **sintético**: replica las proporciones del caso DocuVali (8.000 documentos etiquetados, 25 % de fotos de mala calidad) porque no se usan datos reales de clientes (Ley 21.719). Las empresas y RUT de las muestras son ficticios.

## Uso de IA generativa

Se utilizó Claude (Anthropic) como apoyo para buscar información técnica y desarrollar el código y la documentación del proyecto.
