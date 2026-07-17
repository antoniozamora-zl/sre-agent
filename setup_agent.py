"""
Setup script: crea el agent, environment y vault en CMA.
Ejecutar UNA VEZ. Guarda los IDs en .agent_config.json para el runtime.
"""

import json
import os
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv()

client = anthropic.Anthropic()
CONFIG_FILE = Path(__file__).parent / ".agent_config.json"

SYSTEM_PROMPT = """\
Eres un agente SRE responsable de intervenir y depurar incidentes en producción.

Tu trabajo es diagnosticar la causa raíz de incidentes usando las herramientas disponibles:
1. Consulta métricas de servicios para identificar cuál está degradado.
2. Revisa los logs de error para encontrar patrones.
3. Lista despliegues recientes para correlacionar cambios con el incidente.
4. Examina diffs de commits sospechosos para encontrar el bug.

Proceso de triage:
- Identifica el servicio afectado y la severidad.
- Correlaciona la timeline: ¿qué cambió justo antes del incidente?
- Examina el diff del commit sospechoso.
- Propón la causa raíz y acciones de remediación.
- Si puedes, abre un ticket y comunica al canal de incidentes.

Sé conciso y directo. Prioriza la mitigación sobre la perfección del diagnóstico.\
"""

CUSTOM_TOOLS = [
    {
        "type": "custom",
        "name": "get_service_metrics",
        "description": "Obtiene métricas actuales de todos los servicios: latencia, error rate, RPS, estado, alertas activas.",
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {
                    "type": "string",
                    "description": "Nombre del servicio (opcional, sin él devuelve todos)",
                }
            },
            "required": [],
        },
    },
    {
        "type": "custom",
        "name": "get_error_logs",
        "description": "Obtiene logs de error recientes filtrados por servicio y nivel.",
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {
                    "type": "string",
                    "description": "Nombre del servicio a filtrar",
                },
                "level": {
                    "type": "string",
                    "enum": ["ERROR", "CRITICAL", "WARN", "ALL"],
                    "description": "Nivel mínimo de log (default: ALL)",
                },
            },
            "required": [],
        },
    },
    {
        "type": "custom",
        "name": "get_recent_deployments",
        "description": "Lista los despliegues recientes con commit, autor, servicio y archivos cambiados.",
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {
                    "type": "string",
                    "description": "Filtrar por servicio (opcional)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Número de deploys a devolver (default: 5)",
                },
            },
            "required": [],
        },
    },
    {
        "type": "custom",
        "name": "get_deploy_diff",
        "description": "Obtiene el diff completo de un despliegue específico.",
        "input_schema": {
            "type": "object",
            "properties": {
                "deploy_id": {
                    "type": "string",
                    "description": "ID del despliegue (ej: deploy-0047)",
                }
            },
            "required": ["deploy_id"],
        },
    },
    {
        "type": "custom",
        "name": "open_incident_ticket",
        "description": "Abre un ticket de incidente con causa raíz, severidad y acciones.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Título del incidente"},
                "severity": {
                    "type": "string",
                    "enum": ["P1", "P2", "P3"],
                    "description": "Severidad",
                },
                "root_cause": {
                    "type": "string",
                    "description": "Descripción de la causa raíz",
                },
                "remediation": {
                    "type": "string",
                    "description": "Acciones de remediación propuestas",
                },
                "responsible_commit": {
                    "type": "string",
                    "description": "Hash del commit responsable",
                },
            },
            "required": ["title", "severity", "root_cause", "remediation"],
        },
    },
]


def setup():
    print("=" * 60)
    print("SETUP: Creando agente SRE en Claude Managed Agents")
    print("=" * 60)

    # 1. Create environment
    print("\n[1/3] Creando environment...")
    environment = client.beta.environments.create(
        name="sre-env",
        config={
            "type": "cloud",
            "networking": {"type": "unrestricted"},
        },
    )
    print(f"  Environment: {environment.id}")

    # 2. Create vault + credential
    print("\n[2/3] Creando vault con credencial...")
    vault = client.beta.vaults.create(display_name="sre-credentials")
    print(f"  Vault: {vault.id}")

    credential = client.beta.vaults.credentials.create(
        vault_id=vault.id,
        display_name="PagerDuty API Key (mock)",
        auth={
            "type": "environment_variable",
            "secret_name": "PAGERDUTY_API_KEY",
            "secret_value": "mock-pd-key-for-demo-only",
            "networking": {
                "type": "limited",
                "allowed_hosts": ["api.pagerduty.com"],
            },
        },
    )
    print(f"  Credential: {credential.id} (PAGERDUTY_API_KEY → api.pagerduty.com)")
    print("  La credencial va en vault (no en prompt) porque:")
    print("    - El agente no puede leerla en claro (seguridad)")
    print("    - Se sustituye solo en requests a allowed_hosts (blast radius acotado)")
    print("    - No persiste en el event history de la sesión")

    # 3. Create agent
    print("\n[3/3] Creando agente SRE...")
    agent = client.beta.agents.create(
        name="SRE Triage Agent",
        model="claude-sonnet-4-6",
        system=SYSTEM_PROMPT,
        tools=[
            {"type": "agent_toolset_20260401", "default_config": {"enabled": True}},
            *CUSTOM_TOOLS,
        ],
    )
    print(f"  Agent: {agent.id} (version: {agent.version})")

    # Save config
    config = {
        "agent_id": agent.id,
        "agent_version": agent.version,
        "environment_id": environment.id,
        "vault_id": vault.id,
        "credential_id": credential.id,
    }
    CONFIG_FILE.write_text(json.dumps(config, indent=2))
    print(f"\n  Config guardada en {CONFIG_FILE}")
    print(f"\n  Agent ID:       {agent.id}")
    print(f"  Environment ID: {environment.id}")
    print(f"  Vault ID:       {vault.id}")

    return config


if __name__ == "__main__":
    setup()
