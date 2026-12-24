import json
import time

from fastapi.testclient import TestClient


def wait(c, iid):
    for _ in range(100):
        d = c.get(f"/api/incidents/{iid}").json()
        if d["package"]: return d
        time.sleep(.1)
    raise AssertionError("no package")


def test_end_to_end_over_http(monkeypatch):
    monkeypatch.setenv("CAIRN_SEED_ROWS", "5000"); monkeypatch.setenv("CAIRN_ADMIN_TOKEN", "adm")
    from cairn.lite import app
    with TestClient(app) as c:
        assert c.get("/api/health").json()["execution_permitted"] is False
        assert c.get("/ui/").status_code == 200
        assert c.post("/sim/inject", json={"scenario": "schema_drift"}).status_code == 401
        assert c.post("/sim/inject", json={"scenario": "schema_drift", "seed": 3}, headers={"X-Admin-Token": "adm"}).status_code == 200
        iid = c.post("/api/detect?force=true").json()["opened"][0]
        d = wait(c, iid)
        assert c.post("/api/detect").json()["opened"] == []  # the same signal does not open a second incident
        for kind, needle in (("package", '"execution_permitted": false'), ("report", "## Causal chain"), ("trace", '"events"')):
            assert needle in c.get(f"/api/incidents/{iid}/export/{kind}").text
        assert [i["id"] for i in c.get("/api/incidents?domain=schema_contract&approval=PENDING").json()] == [iid]
        assert c.get("/api/incidents?domain=gcp").json() == [] and c.get("/api/incidents/INC-999").status_code == 404
        t = c.get("/api/telemetry").json()
        assert t["series"] and t["clusters"] and "eyJ" not in json.dumps(t)
        body = {"decision": "APPROVE", "reviewer": "Asha", "sha256": d["sha256"]}
        assert c.post(f"/api/incidents/{iid}/decision", json={**body, "sha256": "x"}).status_code == 409
        assert c.post(f"/api/incidents/{iid}/decision", json=body).json()["execution_permitted"] is False
        # Alertmanager
        hook = {"alerts": [{"status": "firing", "labels": {"alertname": "InsertErrors", "service": "clickhouse"}, "startsAt": d["incident"]["onset"]}]}
        r = c.post("/api/webhooks/alertmanager", json=hook).json()
        assert not r["duplicate"] and wait(c, r["incident_id"])["package"]["failure_domain"] == "schema_contract"
        assert c.post("/api/webhooks/alertmanager", json=hook).json()["duplicate"]
        assert c.post("/api/webhooks/alertmanager", json={"alerts": [{"status": "resolved"}]}).status_code == 422
        odd = {"alerts": [{"status": "firing", "labels": {"alertname": "Mystery", "service": "never-heard-of-it"}, "startsAt": "2020-01-01T00:00:00Z"}]}
        p = wait(c, c.post("/api/webhooks/alertmanager", json=odd).json()["incident_id"])["package"]
        assert p["status"] == "INCONCLUSIVE" and p["missing_evidence"]
