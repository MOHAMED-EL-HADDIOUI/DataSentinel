from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_slo_alert_rules_are_wired_into_prometheus_and_compose() -> None:
    rules = yaml.safe_load((ROOT / "deployments" / "observability" / "alert-rules.yml").read_text())
    alerts = {rule["alert"] for rule in rules["groups"][0]["rules"]}
    assert {
        "DataSentinelApiAvailabilitySlo",
        "DataSentinelApiReadLatencySlo",
        "DataSentinelApiWriteLatencySlo",
        "DataSentinelOutboxDeadLetters",
        "DataSentinelQueueBacklog",
        "DataSentinelNotificationFailures",
    } <= alerts
    prometheus = yaml.safe_load(
        (ROOT / "deployments" / "observability" / "prometheus.yml").read_text()
    )
    assert "/etc/prometheus/rules/*.yml" in prometheus["rule_files"]
    compose = (ROOT / "docker-compose.observability.yml").read_text()
    assert (
        "deployments/observability/alert-rules.yml:/etc/prometheus/rules/datasentinel.yml:ro"
        in compose
    )


def test_kubernetes_draining_pdbs_and_backup_drill_script() -> None:
    api_docs = list(
        yaml.safe_load_all((ROOT / "deployments" / "kubernetes" / "api.yaml").read_text())
    )
    api_deployment = next(doc for doc in api_docs if doc["kind"] == "Deployment")
    container = api_deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["lifecycle"]["preStop"]["exec"]["command"][0] == "/bin/sh"
    web_docs = list(
        yaml.safe_load_all((ROOT / "deployments" / "kubernetes" / "web.yaml").read_text())
    )
    web_deployment = next(doc for doc in web_docs if doc["kind"] == "Deployment")
    assert web_deployment["spec"]["template"]["spec"]["containers"][0]["lifecycle"]["preStop"]
    pdbs = list(yaml.safe_load_all((ROOT / "deployments" / "kubernetes" / "pdb.yaml").read_text()))
    assert len(pdbs) == 3 and all(doc["kind"] == "PodDisruptionBudget" for doc in pdbs)
    kustomization = yaml.safe_load(
        (ROOT / "deployments" / "kubernetes" / "kustomization.yaml").read_text()
    )
    assert "pdb.yaml" in kustomization["resources"]
    script = ROOT / "scripts" / "backup_restore_drill.sh"
    assert script.is_file() and os.access(script, os.X_OK)


def test_env_example_documents_new_runtime_controls() -> None:
    env = (ROOT / ".env.example").read_text()
    for key in (
        "NOTIFICATION_CIRCUIT_BREAKER_THRESHOLD=5",
        "NOTIFICATION_CIRCUIT_BREAKER_COOLDOWN_SECONDS=60",
        "OUTBOX_MAX_ATTEMPTS=10",
    ):
        assert key in env
