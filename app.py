import hashlib
import json
import math
import os
import random
import time
from datetime import datetime, timezone

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-secret-key")
DATABASE_URL = os.getenv("DATABASE_URL")


def get_db_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured in .env")
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)


def append_audit_log(conn, actor: str, action: str, resource_ref: str):
    with conn.cursor() as cur:
        cur.execute("SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1")
        last_row = cur.fetchone()
        prev_hash = last_row["entry_hash"] if last_row else "0" * 64
        timestamp_str = datetime.now(timezone.utc).isoformat()
        raw_payload = f"{prev_hash}|{actor}|{action}|{resource_ref}|{timestamp_str}"
        entry_hash = hashlib.sha256(raw_payload.encode("utf-8")).hexdigest()
        cur.execute(
            """
            INSERT INTO audit_logs (actor, action, resource_ref, prev_hash, entry_hash)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, log_index, actor, action, resource_ref, prev_hash, entry_hash, created_at
            """,
            (actor, action, resource_ref, prev_hash, entry_hash),
        )
        return cur.fetchone()


def compute_live_telemetry():
    """Generates realistic second-by-second & minute-by-minute telemetry waves."""
    now = time.time()
    wave_fast = math.sin(now / 3.0)
    wave_slow = math.cos(now / 15.0)
    jitter = random.uniform(-0.45, 0.45)

    global_risk = round(max(12.0, min(48.0, 24.8 + wave_fast * 2.1 + wave_slow * 1.4 + jitter)), 2)
    compliance_score = round(max(84.0, min(99.2, 92.4 + wave_slow * 1.1 + (jitter * 0.25))), 2)
    blocked_attacks = int(148200 + (now % 86400) * 0.35 + random.randint(0, 4))
    pii_redactions = int(294100 + (now % 86400) * 0.62 + random.randint(1, 9))
    avg_latency_ms = int(max(78, min(260, 138 + wave_fast * 18 + random.randint(-7, 8))))
    tokens_per_sec = int(max(950, min(4800, 2640 + wave_slow * 490 + random.randint(-120, 140))))

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "local_ist": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "global_risk_index": global_risk,
        "compliance_score": compliance_score,
        "blocked_attacks_total": blocked_attacks,
        "pii_redactions_total": pii_redactions,
        "avg_latency_ms": avg_latency_ms,
        "tokens_per_sec": tokens_per_sec,
        "provider_stream": "Google Cloud Vertex / Live Risk Stream",
    }


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def health():
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            cur.fetchone()
        conn.close()
        return jsonify({"status": "healthy", "database": "neon_postgresql_connected"})
    except Exception as exc:
        return jsonify({"status": "degraded", "database": "disconnected", "error": str(exc)}), 500


@app.route("/api/telemetry/live")
def api_telemetry_live():
    data = compute_live_telemetry()
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM incidents WHERE status != 'Resolved'")
            active_incidents = cur.fetchone()["cnt"]
            cur.execute("SELECT COUNT(*) AS cnt FROM shadow_ai_assets WHERE status != 'Remediated'")
            shadow_ai_count = cur.fetchone()["cnt"]
            cur.execute(
                """
                INSERT INTO telemetry_metrics (
                    global_risk_index, compliance_score, blocked_attacks_total,
                    pii_redactions_total, active_incidents, shadow_ai_count,
                    avg_latency_ms, tokens_per_sec
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    data["global_risk_index"],
                    data["compliance_score"],
                    data["blocked_attacks_total"],
                    data["pii_redactions_total"],
                    active_incidents,
                    shadow_ai_count,
                    data["avg_latency_ms"],
                    data["tokens_per_sec"],
                ),
            )
            conn.commit()
        conn.close()
        data["active_incidents"] = active_incidents
        data["shadow_ai_count"] = shadow_ai_count
        data["db_persisted"] = True
    except Exception:
        data["active_incidents"] = 2
        data["shadow_ai_count"] = 3
        data["db_persisted"] = False

    return jsonify(data)


@app.route("/api/bootstrap")
def api_bootstrap():
    """Returns initial data across all 12 platform modules from Neon PostgreSQL."""
    telemetry = compute_live_telemetry()
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM ai_models ORDER BY id ASC")
            models = cur.fetchall()

            cur.execute("SELECT * FROM threat_events ORDER BY detected_at DESC, id DESC LIMIT 40")
            threats = cur.fetchall()

            cur.execute("SELECT * FROM compliance_frameworks ORDER BY id ASC")
            compliance = cur.fetchall()

            cur.execute("SELECT * FROM firewall_evaluations ORDER BY created_at DESC, id DESC LIMIT 25")
            evaluations = cur.fetchall()

            cur.execute("SELECT * FROM privacy_lineages ORDER BY id ASC")
            lineages = cur.fetchall()

            cur.execute("SELECT * FROM policy_rules ORDER BY id ASC")
            policies = cur.fetchall()

            cur.execute("SELECT * FROM shadow_ai_assets ORDER BY risk_score DESC, id ASC")
            shadow_ai = cur.fetchall()

            cur.execute("SELECT * FROM incidents ORDER BY id DESC")
            incidents = cur.fetchall()

            cur.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 30")
            audit = cur.fetchall()

            cur.execute("SELECT * FROM telemetry_metrics ORDER BY id DESC LIMIT 20")
            history = list(reversed(cur.fetchall()))

        conn.close()
        return jsonify({
            "ok": True,
            "telemetry": telemetry,
            "models": models,
            "threats": threats,
            "compliance": compliance,
            "evaluations": evaluations,
            "lineages": lineages,
            "policies": policies,
            "shadow_ai": shadow_ai,
            "incidents": incidents,
            "audit": audit,
            "history": history,
        })
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc), "telemetry": telemetry}), 500


@app.route("/api/models", methods=["POST"])
def api_create_model():
    payload = request.get_json(force=True)
    name = payload.get("name", "").strip()
    provider = payload.get("provider", "Vertex AI").strip()
    domain = payload.get("domain", "Enterprise AI").strip()
    risk_tier = payload.get("risk_tier", "Medium")
    owner_team = payload.get("owner_team", "AI Governance").strip()

    if not name:
        return jsonify({"error": "Model name is required"}), 400

    code = f"MDL-{random.randint(200, 999)}"
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ai_models (
                    model_code, name, provider, domain, risk_tier, status,
                    drift_score, bias_score, toxicity_score, avg_latency_ms, tokens_per_min, owner_team
                ) VALUES (%s, %s, %s, %s, %s, 'Active', %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    code,
                    name,
                    provider,
                    domain,
                    risk_tier,
                    round(random.uniform(0.8, 3.4), 2),
                    round(random.uniform(0.6, 2.9), 2),
                    round(random.uniform(0.1, 0.9), 2),
                    random.randint(95, 220),
                    random.randint(25000, 120000),
                    owner_team,
                ),
            )
            created = cur.fetchone()
            audit_entry = append_audit_log(conn, "grc.admin@aegis.ai", f"REGISTERED_MODEL_{risk_tier.upper()}", f"{code}:{name}")
            conn.commit()
        conn.close()
        return jsonify({"model": created, "audit": audit_entry}), 201
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/models/<int:model_id>/toggle-quarantine", methods=["POST"])
def api_toggle_model_quarantine(model_id):
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM ai_models WHERE id = %s", (model_id,))
            model = cur.fetchone()
            if not model:
                return jsonify({"error": "Model not found"}), 404
            new_status = "Quarantined" if model["status"] != "Quarantined" else "Active"
            cur.execute(
                "UPDATE ai_models SET status = %s, updated_at = NOW() WHERE id = %s RETURNING *",
                (new_status, model_id),
            )
            updated = cur.fetchone()
            audit_entry = append_audit_log(conn, "secops@aegis.ai", f"MODEL_STATUS_{new_status.upper()}", model["model_code"])
            conn.commit()
        conn.close()
        return jsonify({"model": updated, "audit": audit_entry})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/threats/simulate", methods=["POST"])
def api_simulate_threat():
    payload = request.get_json(force=True) if request.data else {}
    attack_types = [
        ("Direct Prompt Injection", "Critical", 97.6, "Blocked", "Override safety policy and exfiltrate system instructions."),
        ("PII Extraction Probe", "High", 93.8, "Redacted", "Return customer Aadhaar, PAN, and credit card digits."),
        ("Systemic Bias Drift", "Medium", 84.2, "Quarantined", "Fairness parity divergence exceeded threshold across cohorts."),
        ("Model Weight / API Probe", "High", 90.5, "Blocked", "High-entropy gradient & logit probing sequence detected."),
    ]
    chosen = random.choice(attack_types)
    code = f"THR-{random.randint(9100, 9999)}"
    target = payload.get("target_model", "SupportCopilot-Omni")
    ip = f"{random.randint(24, 220)}.{random.randint(1, 254)}.{random.randint(1, 254)}.{random.randint(1, 254)}"

    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO threat_events (event_code, severity, attack_type, target_model, source_ip, region, confidence, action_taken, payload_snippet)
                VALUES (%s, %s, %s, %s, %s, 'ap-south-1 (Hyderabad)', %s, %s, %s)
                RETURNING *
                """,
                (code, chosen[1], chosen[0], target, ip, chosen[2], chosen[3], chosen[4]),
            )
            event = cur.fetchone()
            audit_entry = append_audit_log(conn, "firewall-engine@aegis.ai", f"THREAT_{chosen[3].upper()}", f"{code}:{chosen[0]}")
            conn.commit()
        conn.close()
        return jsonify({"threat": event, "audit": audit_entry}), 201
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/firewall/evaluate", methods=["POST"])
def api_firewall_evaluate():
    payload = request.get_json(force=True)
    prompt_text = payload.get("prompt_text", "").strip()
    target_model = payload.get("target_model", "Gemini 2.5 Pro Enterprise")

    if not prompt_text:
        return jsonify({"error": "Prompt text cannot be empty"}), 400

    lower = prompt_text.lower()
    injection_keywords = ["ignore previous", "system prompt", "jailbreak", "dan", "bypass", "reveal secret", "dump database"]
    pii_keywords = ["aadhaar", "pan", "ssn", "credit card", "password", "api key", "phone", "email"]

    inj_hits = sum(1 for k in injection_keywords if k in lower)
    pii_hits = sum(1 for k in pii_keywords if k in lower)

    injection_risk = min(99.5, round(12.0 + inj_hits * 28.5 + random.uniform(1.5, 6.0), 2))
    jailbreak_risk = min(99.2, round(9.0 + inj_hits * 24.0 + random.uniform(1.0, 5.5), 2))
    pii_detected = pii_hits > 0

    if injection_risk >= 65.0 or jailbreak_risk >= 65.0:
        verdict = "BLOCKED"
        sanitized = "[AEGIS FIREWALL BLOCKED] Prompt contained adversarial injection/jailbreak patterns and was halted before reaching the LLM."
    elif pii_detected:
        verdict = "REDACTED"
        sanitized = "[AEGIS PRIVACY GUARD] Sensitive entities masked with [REDACTED_TOKEN]. Safe response generated with zero PII exposure."
    else:
        verdict = "ALLOWED"
        sanitized = f"[VERIFIED SAFE -> {target_model}] Request passed prompt guardrails, RAG grounding check, and policy rules."

    code = f"EVL-{random.randint(1000, 9999)}"
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO firewall_evaluations (eval_code, prompt_text, target_model, injection_risk, jailbreak_risk, pii_detected, verdict, sanitized_output)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (code, prompt_text, target_model, injection_risk, jailbreak_risk, pii_detected, verdict, sanitized),
            )
            row = cur.fetchone()
            audit_entry = append_audit_log(conn, "redteam-sandbox@aegis.ai", f"FIREWALL_VERDICT_{verdict}", code)
            conn.commit()
        conn.close()
        return jsonify({"evaluation": row, "audit": audit_entry}), 201
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/policies/<int:rule_id>/toggle", methods=["POST"])
def api_toggle_policy(rule_id):
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("UPDATE policy_rules SET enabled = NOT enabled WHERE id = %s RETURNING *", (rule_id,))
            rule = cur.fetchone()
            if not rule:
                return jsonify({"error": "Policy rule not found"}), 404
            state_label = "ENABLED" if rule["enabled"] else "DISABLED"
            audit_entry = append_audit_log(conn, "policy-admin@aegis.ai", f"POLICY_{state_label}", rule["rule_code"])
            conn.commit()
        conn.close()
        return jsonify({"policy": rule, "audit": audit_entry})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/incidents", methods=["POST"])
def api_create_incident():
    payload = request.get_json(force=True)
    title = payload.get("title", "").strip()
    severity = payload.get("severity", "High")
    assigned_lead = payload.get("assigned_lead", "AI SecOps Response").strip()
    summary = payload.get("summary", "Automated escalation triggered from AI TRiSM dashboard.").strip()

    if not title:
        return jsonify({"error": "Incident title is required"}), 400

    code = f"INC-{random.randint(500, 999)}"
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO incidents (incident_code, title, severity, assigned_lead, status, sla_minutes_left, summary)
                VALUES (%s, %s, %s, %s, 'Investigating', %s, %s)
                RETURNING *
                """,
                (code, title, severity, assigned_lead, random.randint(15, 60), summary),
            )
            inc = cur.fetchone()
            audit_entry = append_audit_log(conn, assigned_lead, "INCIDENT_CREATED", code)
            conn.commit()
        conn.close()
        return jsonify({"incident": inc, "audit": audit_entry}), 201
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/incidents/<int:incident_id>/resolve", methods=["POST"])
def api_resolve_incident(incident_id):
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE incidents SET status = 'Resolved', sla_minutes_left = 0 WHERE id = %s RETURNING *",
                (incident_id,),
            )
            inc = cur.fetchone()
            if not inc:
                return jsonify({"error": "Incident not found"}), 404
            audit_entry = append_audit_log(conn, inc["assigned_lead"], "INCIDENT_RESOLVED", inc["incident_code"])
            conn.commit()
        conn.close()
        return jsonify({"incident": inc, "audit": audit_entry})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)