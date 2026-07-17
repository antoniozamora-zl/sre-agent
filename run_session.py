"""
Runtime: crea sesión, envía incidente, maneja custom tools y streaming.
Demuestra: desacople cerebro/manos, streaming SSE, outcomes, session states.
"""

import json
import sys
import time
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv()

client = anthropic.Anthropic()
CONFIG_FILE = Path(__file__).parent / ".agent_config.json"
MOCK_DIR = Path(__file__).parent / "mock_data"

# ---------------------------------------------------------------------------
# Custom tool implementations (bring your own compute — runs en tu laptop)
# ---------------------------------------------------------------------------

def get_service_metrics(service: str = None) -> str:
    data = json.loads((MOCK_DIR / "metrics.json").read_text())
    if service and service in data["services"]:
        return json.dumps({"services": {service: data["services"][service]},
                           "alerts_active": [a for a in data["alerts_active"] if a["service"] == service]})
    return json.dumps(data)


def get_error_logs(service: str = None, level: str = "ALL") -> str:
    logs = json.loads((MOCK_DIR / "logs.json").read_text())
    if service:
        logs = [l for l in logs if l["service"] == service]
    if level != "ALL":
        severity = {"CRITICAL": 4, "ERROR": 3, "WARN": 2}
        min_sev = severity.get(level, 0)
        logs = [l for l in logs if severity.get(l["level"], 0) >= min_sev]
    return json.dumps(logs)


def get_recent_deployments(service: str = None, limit: int = 5) -> str:
    deploys = json.loads((MOCK_DIR / "deployments.json").read_text())
    if service:
        deploys = [d for d in deploys if d["service"] == service]
    return json.dumps(deploys[:limit])


def get_deploy_diff(deploy_id: str) -> str:
    diff_file = MOCK_DIR / f"diff_{deploy_id.replace('-', '_')}.txt"
    if diff_file.exists():
        return diff_file.read_text()
    return f"Diff no encontrado para {deploy_id}"


def open_incident_ticket(**kwargs) -> str:
    ticket_id = f"INC-{int(time.time()) % 10000}"
    return json.dumps({
        "status": "created",
        "ticket_id": ticket_id,
        "url": f"https://incidents.internal/tickets/{ticket_id}",
        **kwargs,
    })


TOOL_HANDLERS = {
    "get_service_metrics": get_service_metrics,
    "get_error_logs": get_error_logs,
    "get_recent_deployments": get_recent_deployments,
    "get_deploy_diff": get_deploy_diff,
    "open_incident_ticket": open_incident_ticket,
}


def run_custom_tool(name: str, inputs: dict) -> str:
    handler = TOOL_HANDLERS.get(name)
    if not handler:
        return json.dumps({"error": f"Unknown tool: {name}"})
    try:
        return handler(**inputs)
    except Exception as e:
        return json.dumps({"error": str(e)})


# ---------------------------------------------------------------------------
# Session runner with streaming + outcome
# ---------------------------------------------------------------------------

def run_incident_session(incident_message: str, use_outcome: bool = True):
    config = json.loads(CONFIG_FILE.read_text())

    print("=" * 70)
    print("SRE AGENT — Claude Managed Agents")
    print("=" * 70)

    # Upload log file as session resource via Files API
    print("\n[Files API] Subiendo logs como recurso de sesión...")
    log_path = MOCK_DIR / "logs.json"
    with open(log_path, "rb") as f:
        uploaded_file = client.beta.files.upload(file=f)
    print(f"  File ID: {uploaded_file.id}")

    # Create session
    print("\n[Session] Creando sesión con agent + environment + vault + file...")
    session = client.beta.sessions.create(
        agent={
            "type": "agent",
            "id": config["agent_id"],
            "version": config["agent_version"],
        },
        environment_id=config["environment_id"],
        vault_ids=[config["vault_id"]],
        title="Incident Triage — Connection Pool Exhaustion",
        resources=[
            {
                "type": "file",
                "file_id": uploaded_file.id,
                "mount_path": "/workspace/incident_logs.json",
            }
        ],
    )
    print(f"  Session ID: {session.id}")
    print(f"  Status: {session.status}")
    print(f"  Trace: https://platform.claude.com/workspaces/default/sessions/{session.id}")

    # Track session states for the report
    states_seen = [session.status]
    tool_calls_log = []
    agent_messages = []
    t_start = time.monotonic()
    t_first_token = None

    # Define outcome (rubric-based)
    outcome_events = []
    if use_outcome:
        outcome_events = [{
            "type": "user.define_outcome",
            "description": "Diagnosticar el incidente de connection pool exhaustion",
            "rubric": (
                "1. Identificó el servicio afectado (orders-db) y la severidad (critical).\n"
                "2. Correlacionó el incidente con el deploy reciente (deploy-0047, commit a3f8c21).\n"
                "3. Encontró el bug en el diff: get_bulk_connection() no libera conexiones.\n"
                "4. Propuso remediación concreta (rollback o fix del pool.release).\n"
                "5. Abrió un ticket de incidente con la información completa."
            ),
            "max_iterations": 3,
        }]

    # Stream-first: open stream, then send message
    print("\n[Streaming] Iniciando stream SSE...\n")
    print("-" * 70)

    iteration = 0
    max_loops = 20

    while iteration < max_loops:
        iteration += 1
        with client.beta.sessions.events.stream(
            session_id=session.id,
        ) as stream:
            # Send message + outcome on first iteration
            if iteration == 1:
                events_to_send = [
                    {
                        "type": "user.message",
                        "content": [{"type": "text", "text": incident_message}],
                    },
                    *outcome_events,
                ]
                client.beta.sessions.events.send(
                    session_id=session.id,
                    events=events_to_send,
                )
                print(f"[Outcome] Rúbrica definida: diagnóstico completo del incidente\n")

            tool_calls = []
            for event in stream:
                # Track states
                if event.type.startswith("session.status_"):
                    state = event.type.replace("session.status_", "")
                    if state not in states_seen:
                        states_seen.append(state)
                    print(f"\n  [{state.upper()}]", end="", flush=True)

                elif event.type == "agent.message":
                    if t_first_token is None:
                        t_first_token = time.monotonic()
                    for block in event.content:
                        if block.type == "text":
                            agent_messages.append(block.text)
                            print(block.text, end="", flush=True)

                elif event.type == "agent.custom_tool_use":
                    tool_calls.append(event)
                    tool_calls_log.append({
                        "tool": event.name,
                        "input": event.input,
                        "id": event.id,
                    })
                    print(f"\n  [TOOL] {event.name}({json.dumps(event.input, ensure_ascii=False)[:80]})", flush=True)

                elif event.type == "agent.tool_use":
                    print(f"\n  [SANDBOX TOOL] {event.name}", flush=True)

                elif event.type == "agent.tool_result":
                    pass

                elif event.type.startswith("span.outcome"):
                    print(f"\n  [OUTCOME] {event.type}", flush=True)

                elif event.type == "session.status_idle":
                    break

                elif event.type == "session.status_terminated":
                    states_seen.append("terminated")
                    print("\n\n  [TERMINATED]", flush=True)
                    break

            # If terminated, we're done
            if "terminated" in states_seen:
                break

            # If no tool calls pending, check if agent is truly done
            if not tool_calls:
                break

            # Process custom tool calls (bring your own compute)
            results = []
            for call in tool_calls:
                result = run_custom_tool(call.name, call.input)
                results.append({
                    "type": "user.custom_tool_result",
                    "custom_tool_use_id": call.id,
                    "content": [{"type": "text", "text": result}],
                })
                print(f"  [RESULT] {call.name} → {len(result)} chars", flush=True)

            client.beta.sessions.events.send(
                session_id=session.id,
                events=results,
            )

    t_end = time.monotonic()

    # Report
    print("\n" + "=" * 70)
    print("REPORTE DE SESIÓN")
    print("=" * 70)
    print(f"\n  Session ID:    {session.id}")
    print(f"  Estados vistos: {' → '.join(states_seen)}")
    print(f"  Tool calls:    {len(tool_calls_log)}")
    for tc in tool_calls_log:
        print(f"    - {tc['tool']}({json.dumps(tc['input'], ensure_ascii=False)[:60]})")
    print(f"  TTFT:          {(t_first_token - t_start)*1000:.0f}ms" if t_first_token else "  TTFT: N/A")
    print(f"  Duración total: {t_end - t_start:.1f}s")
    print(f"  File uploaded: {uploaded_file.id}")

    # Verify file cleanup
    print(f"\n[Cleanup] Verificando gestión de datos...")
    try:
        files = client.beta.files.list(scope_id=session.id)
        print(f"  Archivos en sesión: {len(files.data)}")
    except Exception:
        print("  (files.list no disponible para esta sesión)")

    # Save transcript
    transcript_path = Path(__file__).parent / "docs" / "transcript.json"
    transcript = {
        "session_id": session.id,
        "states_seen": states_seen,
        "tool_calls": tool_calls_log,
        "ttft_ms": round((t_first_token - t_start) * 1000) if t_first_token else None,
        "duration_s": round(t_end - t_start, 1),
        "agent_messages": agent_messages,
    }
    transcript_path.write_text(json.dumps(transcript, indent=2, ensure_ascii=False))
    print(f"\n  Transcript guardado en {transcript_path}")

    return session


# ---------------------------------------------------------------------------
# Session state exercise: idle → resume → terminate
# ---------------------------------------------------------------------------

def exercise_session_states(session_id: str):
    """Demuestra el ciclo de estados enviando un mensaje a una sesión idle."""
    print("\n" + "=" * 70)
    print("EJERCICIO DE ESTADOS DE SESIÓN")
    print("=" * 70)

    # Check current state
    session = client.beta.sessions.retrieve(session_id=session_id)
    print(f"\n  Estado actual: {session.status}")

    if session.status == "idle":
        print("  Enviando mensaje a sesión idle para reanudarla...")
        with client.beta.sessions.events.stream(session_id=session_id) as stream:
            client.beta.sessions.events.send(
                session_id=session_id,
                events=[{
                    "type": "user.message",
                    "content": [{"type": "text", "text": "Resume: ¿cuál fue la causa raíz que identificaste? Responde en una oración."}],
                }],
            )
            for event in stream:
                if event.type == "agent.message":
                    for block in event.content:
                        if block.type == "text":
                            print(f"  Agent: {block.text}", flush=True)
                elif event.type == "session.status_idle":
                    print(f"\n  Estado: idle (reanudación exitosa)")
                    break
                elif event.type == "session.status_terminated":
                    print(f"\n  Estado: terminated")
                    break

    # Delete session (cleanup + privacy)
    print(f"\n  Borrando sesión {session_id}...")
    try:
        client.beta.sessions.delete(session_id=session_id)
        print("  Sesión eliminada — archivos y datos purgados")
    except Exception as e:
        print(f"  Archive en su lugar: {e}")
        try:
            client.beta.sessions.archive(session_id=session_id)
            print("  Sesión archivada")
        except Exception:
            pass


if __name__ == "__main__":
    INCIDENT = (
        "ALERTA CRÍTICA: Connection pool exhausted en orders-db. "
        "98/100 conexiones en uso, nuevas conexiones rechazadas. "
        "API gateway reportando 502s y circuit breaker abierto. "
        "Investiga la causa raíz, identifica el commit responsable, "
        "y abre un ticket de incidente."
    )

    session = run_incident_session(INCIDENT)

    if "--exercise-states" in sys.argv:
        exercise_session_states(session.id)
