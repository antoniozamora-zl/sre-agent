# SRE Triage Agent — Claude Managed Agents

Agente SRE desplegado en Claude Managed Agents (CMA) para triage de incidentes en producción. Demuestra desacople cerebro/manos, streaming SSE, outcomes, vaults y webhooks.

## Arquitectura

```
PagerDuty ──webhook──→ webhook_handler.py ──→ CMA Session
                                                  │
                              ┌────────────────────┘
                              ▼
SSE Stream ◄── CMA Server-Side Loop ──→ Built-in tools (bash/read/grep)
                              │
                              ▼
                    Custom tools (tu laptop)
                    ├── get_service_metrics()
                    ├── get_error_logs()
                    ├── get_recent_deployments()
                    ├── get_deploy_diff()
                    └── open_incident_ticket()
```

## Setup

```bash
# 1. Crear venv
python -m venv venv
source venv/Scripts/activate  # Windows
pip install -r requirements.txt

# 2. Configurar API key
cp .env.template .env
# Editar .env con tu ANTHROPIC_API_KEY (debe tener acceso a beta CMA)

# 3. Crear agent + environment + vault (UNA VEZ)
python setup_agent.py

# 4. Correr sesión de triage
python run_session.py

# 5. Con ejercicio de estados
python run_session.py --exercise-states

# 6. Simular webhook
python webhook_handler.py
```

## Archivos

```
sre-agent/
  setup_agent.py        — Crea agent, environment, vault en CMA (una vez)
  run_session.py         — Runtime: sesión, streaming, custom tools, outcome
  webhook_handler.py     — Webhook: PagerDuty → nueva sesión del agente
  mock_data/
    metrics.json         — Métricas de servicios (simula Datadog)
    logs.json            — Logs de error (simula ELK/CloudWatch)
    deployments.json     — Deploys recientes (simula GitHub/ArgoCD)
    diff_deploy_0047.txt — Diff del commit con el bug
  docs/
    cma-report.md        — Reporte: TTFT, vaults, outcomes, criterio migración
    transcript.json      — Transcript de la sesión (generado al correr)
  .env.template          — Template para API key
  requirements.txt       — Dependencias
```

## Checklist del taller

| Item | Estado |
|------|--------|
| Agent endpoint con system prompt simple | `setup_agent.py` |
| Environment + bring your own compute (5 custom tools) | `run_session.py` |
| Streaming SSE con estados running/idle/terminated | `run_session.py` |
| Session persiste al cerrar laptop | Server-side loop |
| Diagnóstico correcto del pool exhaustion | Bug en `get_bulk_connection()` |
| Outcome con rúbrica | 5 puntos en `run_session.py` |
| Vault con credencial (PagerDuty API key) | `setup_agent.py` |
| Webhook externo (PagerDuty → sesión) | `webhook_handler.py` |
| Files API (logs subidos como recurso) | `run_session.py` |
| Reporte TTFT + criterio migración | `docs/cma-report.md` |
