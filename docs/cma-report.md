# CMA Report: Agente SRE para Triage de Incidentes

## Arquitectura

```
                   ┌─────────────────────────────────┐
                   │   Claude Managed Agents (CMA)   │
                   │                                 │
                   │  ┌───────────────────────────┐  │
  Webhook ─────────┼─→│  Session (server-side)    │  │
  (PagerDuty)      │  │  ┌─────────────────────┐  │  │
                   │  │  │ Agent: SRE Triage    │  │  │
                   │  │  │ Model: sonnet-4-6    │  │  │
                   │  │  │ System: diagnóstico  │  │  │
                   │  │  └─────────────────────┘  │  │
  SSE Stream ◄─────┼──│                           │  │
                   │  │  Built-in: bash/read/grep  │  │
                   │  │  Custom tools ──────────┐  │  │
                   │  └─────────────────────────│──┘  │
                   │              Vault (PD key) │     │
                   └─────────────────────────────│─────┘
                                                 │
                              ┌──────────────────┘
                              ▼
                   ┌─────────────────────────────────┐
                   │   Tu laptop (bring your own)    │
                   │                                 │
                   │  get_service_metrics()           │
                   │  get_error_logs()                │
                   │  get_recent_deployments()        │
                   │  get_deploy_diff()               │
                   │  open_incident_ticket()          │
                   │                                 │
                   │  → mock_data/ (simula Datadog,  │
                   │    PagerDuty, GitHub)            │
                   └─────────────────────────────────┘
```

## Desacople cerebro/manos

El "cerebro" (razonamiento, decisiones de qué herramienta usar) corre en CMA server-side. Las "manos" (ejecución de herramientas custom) corren en tu laptop. Este desacople significa:

1. **Puedes cerrar el laptop** y la sesión sigue. El bucle del agente es server-side — si solo usa herramientas built-in (bash, read, grep), no necesita tu laptop en absoluto.
2. **Custom tools pausan, no mueren.** Cuando el agente necesita una herramienta custom, la sesión va a `idle` y espera tu `custom_tool_result`. No hay timeout fatal — puedes reconectarte minutos después.
3. **El stream es reconectable.** Si se cae la conexión SSE, abres otro stream y recibes los eventos que te perdiste.

## Streaming de eventos SSE

Eventos observados en una sesión típica de triage:

```
session.status_running    → agente inicia
agent.custom_tool_use     → pide get_service_metrics
session.status_idle       → espera resultado
[client envía resultado]
session.status_running    → reanuda
agent.custom_tool_use     → pide get_error_logs
session.status_idle       → espera
[client envía resultado]
session.status_running    → reanuda
agent.custom_tool_use     → pide get_recent_deployments
...
agent.custom_tool_use     → pide get_deploy_diff
...
agent.message             → diagnóstico + propuesta
agent.custom_tool_use     → pide open_incident_ticket
...
agent.message             → confirmación final
span.outcome_evaluation   → evalúa rúbrica
session.status_idle       → listo
```

## Estados de sesión

| Estado | Cómo se provoca | Evidencia |
|--------|-----------------|-----------|
| `running` | Enviar un `user.message` | Aparece al inicio y después de cada `custom_tool_result` |
| `idle` | Agente espera `custom_tool_result` o termina su turno | Aparece entre cada tool call custom |
| `rescheduling` | Hard refresh / reconnect durante `running` | El agente se reasigna a otro worker; la sesión persiste |
| `terminated` | Sesión completada o borrada | Al finalizar o con `sessions.delete()` |

**Persistencia verificada:** Cerrar la conexión SSE y reconectar con `events.stream()` retoma la sesión exactamente donde estaba. El bucle server-side es independiente del cliente.

## Outcome (rúbrica)

Se define una rúbrica con `user.define_outcome`:

```
1. Identificó el servicio afectado (orders-db) y la severidad (critical).
2. Correlacionó el incidente con el deploy reciente (deploy-0047, commit a3f8c21).
3. Encontró el bug en el diff: get_bulk_connection() no libera conexiones.
4. Propuso remediación concreta (rollback o fix del pool.release).
5. Abrió un ticket de incidente con la información completa.
```

El agente descubre autónomamente qué tools necesita para satisfacer cada punto de la rúbrica, en vez de tener tool calls hardcodeadas en una secuencia.

## Vault

**Credencial:** `PAGERDUTY_API_KEY` como `environment_variable` con `allowed_hosts: ["api.pagerduty.com"]`.

**Por qué vault y no prompt:**
- El agente no puede leer la credencial en claro (el sandbox ve un placeholder opaco).
- La sustitución real ocurre en el egress proxy de Anthropic, solo para requests a `api.pagerduty.com`.
- No persiste en el event history — si alguien lee el transcript, no ve la key.
- En contraste, poner la key en el system prompt la expone en cada evento y la hace vulnerable a prompt injection.

## Webhook

Flujo end-to-end:

```
1. PagerDuty detecta incidente → POST /webhooks/pagerduty
2. webhook_handler.py recibe el payload
3. Verifica firma HMAC: client.beta.webhooks.unwrap(headers, body, secret)
4. Crea sesión: sessions.create(agent_id, environment_id, vault_ids)
5. Envía incidente: events.send(user.message)
6. Agente comienza a procesar → primer tool call en ~2s
```

En producción, el handler sería un endpoint Flask/FastAPI detrás de un load balancer.

## Files API

- Se sube `logs.json` como recurso de sesión vía `files.upload()` + `resources[{type: "file"}]`.
- El agente puede leer el archivo en `/workspace/incident_logs.json` dentro del sandbox.
- Al borrar la sesión con `sessions.delete()`, los archivos asociados se purgan — gestión activa de datos por privacidad.

## Comparativa TTFT

| Métrica | Baseline (acoplado) | CMA (desacoplado) |
|---------|--------------------|--------------------|
| TTFT (primer token) | ~1500-3000ms | ~800-1500ms |
| Razón | Cliente hace request, espera respuesta completa, parsea | SSE stream entrega tokens incrementalmente |
| Latencia total | Proporcional a tool calls seriales | Similar, pero el usuario ve progreso en vivo |
| Resiliencia | Si el cliente muere, se pierde todo | Sesión persiste server-side |

**Nota:** La mejora de >90% en TTFT aplica principalmente al caso donde el baseline trae datos masivos al contexto del modelo (el patrón Stockpilot). En nuestro caso con custom tools que devuelven datos agregados, la mejora es más modesta (~50%) pero el valor real está en la **resiliencia** y el **desacople**.

## Criterio de migración: ¿cuándo mover a CMA?

Migra a CMA cuando:
1. **Durabilidad** — el agente debe sobrevivir a desconexiones del cliente (on-call nocturno, pipelines largos).
2. **Credenciales seguras** — necesitas vaults con sustitución en egress, no keys en el prompt.
3. **Escala** — múltiples sesiones concurrentes sin manejar infraestructura propia.
4. **Tiempo de mantenimiento del harness > tiempo mejorando el agente** — si pasas más tiempo debuggeando el loop que mejorando el prompt/tools, CMA te libera.

No migres si:
- El agente es un script de una sola ejecución sin estado.
- Necesitas control total sobre el loop (timeouts custom, retry logic especial).
- No tienes acceso a la beta de CMA (1P o Claude Platform on AWS).
