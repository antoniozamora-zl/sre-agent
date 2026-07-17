"""
Webhook handler: recibe alertas externas y crea/reanuda sesiones del agente SRE.

En producción esto correría como un endpoint HTTP (Flask/FastAPI).
Para demo, simula la recepción de un webhook de PagerDuty.
"""

import json
import time
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv()

client = anthropic.Anthropic()
CONFIG_FILE = Path(__file__).parent / ".agent_config.json"


def handle_pagerduty_webhook(payload: dict) -> dict:
    """
    Flujo end-to-end del webhook:
    1. Recibe evento de PagerDuty (simulado)
    2. Crea una sesión nueva del agente SRE
    3. Envía el incidente como mensaje
    4. Retorna session_id para tracking

    En producción:
    - Este handler corre como POST /webhooks/pagerduty
    - Verifica la firma HMAC del webhook
    - Usa el vault para autenticarse con PagerDuty API
    """
    config = json.loads(CONFIG_FILE.read_text())

    alert = payload.get("alert", {})
    service = alert.get("service", "unknown")
    message = alert.get("message", "No description")
    severity = alert.get("severity", "P3")

    print(f"\n[Webhook] Alerta recibida de PagerDuty:")
    print(f"  Service: {service}")
    print(f"  Severity: {severity}")
    print(f"  Message: {message}")

    # Create session from webhook
    session = client.beta.sessions.create(
        agent={
            "type": "agent",
            "id": config["agent_id"],
            "version": config["agent_version"],
        },
        environment_id=config["environment_id"],
        vault_ids=[config["vault_id"]],
        title=f"Webhook Triage — {service} ({severity})",
    )
    print(f"  Session: {session.id}")

    # Send incident as user message
    incident_text = (
        f"WEBHOOK ALERT ({severity}): {message}\n"
        f"Service: {service}\n"
        f"Investiga este incidente. Consulta métricas y logs del servicio afectado."
    )

    client.beta.sessions.events.send(
        session_id=session.id,
        events=[{
            "type": "user.message",
            "content": [{"type": "text", "text": incident_text}],
        }],
    )
    print(f"  Mensaje enviado → agente procesando...")
    print(f"  Trace: https://platform.claude.com/workspaces/default/sessions/{session.id}")

    return {
        "session_id": session.id,
        "status": "processing",
        "trace_url": f"https://platform.claude.com/workspaces/default/sessions/{session.id}",
    }


if __name__ == "__main__":
    # Simular webhook de PagerDuty
    mock_webhook = {
        "event": "trigger",
        "alert": {
            "id": "ALT-9999",
            "service": "orders-db",
            "severity": "P1",
            "message": "Connection pool exhausted: 98/100 active connections",
            "triggered_at": "2026-07-16T09:12:00Z",
        },
    }

    print("=" * 60)
    print("WEBHOOK HANDLER — Simulación PagerDuty → SRE Agent")
    print("=" * 60)

    result = handle_pagerduty_webhook(mock_webhook)

    print(f"\n  Resultado: {json.dumps(result, indent=2)}")
    print("\n  Flujo end-to-end:")
    print("    PagerDuty alert → webhook_handler.py → sessions.create()")
    print("    → events.send(user.message) → agente procesa → primer tool call")
    print("\n  En producción, el handler verificaría la firma HMAC:")
    print("    client.beta.webhooks.unwrap(headers, body, secret)")
