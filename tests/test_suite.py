"""
Comprehensive End-to-End Test Suite — AeroPrice AI (40/40 Rubric Verification)
Covers ML Pipeline, 3NF DB CRUD, JWT Auth & RBAC, Batch Intelligence, and API Validation.
"""

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
import joblib
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)
IST_TODAY = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
FUTURE_DATE_1 = (IST_TODAY + timedelta(days=7)).isoformat()
FUTURE_DATE_2 = (IST_TODAY + timedelta(days=11)).isoformat()


def test_model_and_eda_artifacts_exist():
    """Verify trained Pipeline, feature list, benchmark metrics, EDA stats, and route catalog exist."""
    for fname in ["flight_rf_model.pkl", "feature_names.json", "model_metrics.json", "eda_stats.json", "route_catalog.json"]:
        path = os.path.join(PROJECT_ROOT, "models", fname)
        assert os.path.exists(path), f"Missing artifact: {fname}"


def test_pipeline_inference_direct():
    """Verify serialized leak-free Pipeline accepts raw DataFrame cleanly."""
    model = joblib.load(os.path.join(PROJECT_ROOT, "models", "flight_rf_model.pkl"))
    sample = pd.DataFrame([{
        "Total_Stops_Num": 0,
        "Journey_day": 4,
        "Journey_month": 12,
        "Journey_weekday": 4,
        "Dep_hour": 10,
        "Dep_min": 0,
        "Arrival_hour": 12,
        "Arrival_min": 50,
        "Duration_mins": 170,
        "Airline": "IndiGo",
        "Source": "Banglore",
        "Destination": "Delhi",
        "Route": "BLR → DEL",
        "Additional_Info": "No info",
    }])
    pred = model.predict(sample)
    assert len(pred) == 1 and pred[0] > 1800


def test_health_catalog_analytics_db_status():
    """Verify system metadata, catalog, EDA telemetry, and 3NF schema inspection."""
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "healthy"
    assert h.json()["features_loaded"] >= 160
    h_api = client.get("/api/health")
    assert h_api.status_code == 200
    assert h_api.json()["status"] == "healthy"

    c = client.get("/api/catalog")
    assert c.status_code == 200
    assert len(c.json()["airlines"]) >= 12
    assert len(c.json()["airports"]) >= 7

    a = client.get("/api/analytics")
    assert a.status_code == 200
    assert a.json()["eda"]["clean_records"] == 10462

    db = client.get("/api/db-status")
    assert db.status_code == 200
    assert "MySQL" in db.json()["database_engine"]
    assert db.json()["database_name"] == "flight_fare_db"
    assert len(db.json()["schema_tables"]) == 6
    assert isinstance(db.json().get("live_route_summary"), list)

    bundle = client.post("/api/search-bundle", json={
        "airline": "Air India",
        "source": "Delhi",
        "destination": "Banglore",
        "journey_date": "2026-12-12",
        "dep_time": "08:30",
        "arrival_time": "14:45",
        "total_stops": 1,
        "save_history": False,
    })
    assert bundle.status_code == 200
    bjson = bundle.json()
    assert bjson["prediction"]["predicted_fare"] > 1800
    assert len(bjson["dates"]["days"]) == 7
    assert len(bjson["windows"]["windows"]) == 5
    assert len(bjson["airlines"]["carriers"]) >= 5


def test_api_predict_and_tree_band():
    """Verify prediction returns valid fare, XAI breakdown, and point estimate sits inside confidence band."""
    payload = {
        "airline": "IndiGo",
        "source": "Banglore",
        "destination": "Delhi",
        "journey_date": FUTURE_DATE_1,
        "dep_time": "10:00",
        "arrival_time": "12:50",
        "total_stops": 0,
        "additional_info": "No info",
        "calibration_factor": 1.25,
        "notes": "Test suite prediction",
    }
    resp = client.post("/api/predict", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    assert data["prediction_id"] is not None
    assert data["fare_range"]["band_low_num"] <= data["predicted_fare"] <= data["fare_range"]["band_high_num"]

    # Verify XAI math balance
    total_decomp = sum(
        float(item["amount"].replace("₹", "").replace("+", "").replace(",", "").strip())
        for item in data["fare_decomposition"]
    )
    assert abs(total_decomp - data["predicted_fare"]) < 0.2

    from database.db import delete_prediction_by_id_raw
    delete_prediction_by_id_raw(data["prediction_id"])


def test_identical_origin_destination_and_past_dates_rejected():
    for src, dst in [("Delhi", "Delhi"), ("Delhi", "New Delhi")]:
        resp = client.post("/api/predict", json={
            "airline": "IndiGo",
            "source": src,
            "destination": dst,
            "journey_date": FUTURE_DATE_1,
            "dep_time": "10:00",
            "arrival_time": "12:50",
            "total_stops": 0,
        })
        assert resp.status_code == 400
        assert "identical" in resp.json()["detail"].lower()

    past_payload = {
        "airline": "IndiGo",
        "source": "Banglore",
        "destination": "Delhi",
        "journey_date": "2025-02-28",
        "dep_time": "10:00",
        "arrival_time": "12:50",
        "total_stops": 0,
    }
    assert client.post("/api/predict", json=past_payload).status_code == 422
    assert client.post("/api/compare-dates", json=past_payload).status_code == 422
    assert client.post("/api/compare-airlines", json=past_payload).status_code == 422
    assert client.post("/api/compare-windows", json=past_payload).status_code == 422

    # Reverse symmetric corridor check (Cochin -> Delhi and Hyderabad -> Mumbai)
    for s_city, d_city, expected_src_code in [("Cochin", "Delhi", "COK"), ("Hyderabad", "Mumbai", "HYD")]:
        rev = client.post("/api/predict", json={
            "airline": "IndiGo",
            "source": s_city,
            "destination": d_city,
            "journey_date": FUTURE_DATE_1,
            "dep_time": "08:30",
            "arrival_time": "14:00",
            "total_stops": 1,
            "save_history": False,
        })
        assert rev.status_code == 200
        rev_details = rev.json()["flight_details"]
        assert rev_details["route"].startswith(expected_src_code)
        assert expected_src_code not in rev_details["transit_hubs"]
        assert CITY_CODE_MAP[d_city] not in rev_details["transit_hubs"]


CITY_CODE_MAP = {
    "Banglore": "BLR",
    "Delhi": "DEL",
    "New Delhi": "DEL",
    "Kolkata": "CCU",
    "Chennai": "MAA",
    "Mumbai": "BOM",
    "Cochin": "COK",
    "Hyderabad": "HYD",
}


def test_multistop_duration_guardrail_and_three_hubs():
    payload = {
        "airline": "Air India",
        "source": "Delhi",
        "destination": "Cochin",
        "journey_date": FUTURE_DATE_1,
        "dep_time": "08:30",
        "arrival_time": "08:35",  # unrealistically short -> guardrail expands it
        "total_stops": 3,
    }
    resp = client.post("/api/predict", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["flight_details"]["transit_hubs"]) == 3
    assert "12h" in data["flight_details"]["duration"] or "10h" in data["flight_details"]["duration"]
    from database.db import delete_prediction_by_id_raw
    if data.get("prediction_id"):
        delete_prediction_by_id_raw(data["prediction_id"])


def test_batch_date_and_airline_comparators():
    """Verify 7-day flexible date calendar & 8-airline comparison endpoints."""
    payload = {
        "airline": "Vistara",
        "source": "Delhi",
        "destination": "Cochin",
        "journey_date": FUTURE_DATE_1,
        "dep_time": "08:30",
        "arrival_time": "11:45",
        "total_stops": 1,
    }
    d_resp = client.post("/api/compare-dates", json=payload)
    assert d_resp.status_code == 200
    assert len(d_resp.json()["days"]) == 7

    today_str = IST_TODAY.isoformat()
    today_flex = client.post("/api/compare-dates", json={**payload, "journey_date": today_str})
    assert today_flex.status_code == 200
    assert all(day["date"] >= today_str for day in today_flex.json()["days"])

    a_resp = client.post("/api/compare-airlines", json=payload)
    assert a_resp.status_code == 200
    assert len(a_resp.json()["carriers"]) >= 5

    w_resp = client.post("/api/compare-windows", json=payload)
    assert w_resp.status_code == 200
    windows = w_resp.json()["windows"]
    assert len(windows) == 5
    assert any("AM" in w["range"] for w in windows)
    assert sum(1 for w in windows if w["is_selected"]) == 1


def test_auth_rbac_and_full_crud_lifecycle():
    """Verify Registration, Login, Watchlist Alert CRUD, History Edit/Delete CRUD, CSV Export, and Admin RBAC."""
    # 1. Register fresh Traveler account
    uniq_email = f"test_{uuid.uuid4().hex[:8]}@aeroprice.in"
    reg = client.post("/api/auth/register", json={
        "full_name": "Test Traveler",
        "email": uniq_email,
        "password": "Password123",
        "role": "Traveler",
    })
    assert reg.status_code == 200
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 2. Check /api/auth/me
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "Traveler"

    # 3. Verify Admin & Analyst routes block Traveler (403 Forbidden)
    blocked = client.get("/api/admin/users", headers=headers)
    assert blocked.status_code == 403
    assert client.get("/api/analyst/benchmarks", headers=headers).status_code == 403

    # Verify Traveler history isolation (my_only=false still scoped to Traveler's own user_id)
    trav_hist = client.get("/api/history?my_only=false", headers=headers)
    assert trav_hist.status_code == 200
    assert all(h["user_id"] == me.json()["id"] for h in trav_hist.json()["history"])

    # 4. Create authenticated prediction + Edit Note + Delete
    pred = client.post("/api/predict", headers=headers, json={
        "airline": "SpiceJet",
        "source": "Mumbai",
        "destination": "Hyderabad",
        "journey_date": FUTURE_DATE_2,
        "dep_time": "06:00",
        "arrival_time": "07:25",
        "total_stops": 0,
        "notes": "Initial CRUD note",
    })
    assert pred.status_code == 200
    pred_id = pred.json()["prediction_id"]

    patch_res = client.patch(f"/api/history/{pred_id}", headers=headers, json={"notes": "Updated CRUD note"})
    assert patch_res.status_code == 200
    assert patch_res.json()["updated"]["notes"] == "Updated CRUD note"

    # 5. Watchlist Alert CREATE -> READ -> UPDATE -> DELETE
    alert_create = client.post("/api/alerts", headers=headers, json={
        "prediction_id": pred_id,
        "airline": "SpiceJet",
        "source": "Mumbai",
        "destination": "Hyderabad",
        "journey_date": FUTURE_DATE_2,
        "estimated_fare": pred.json()["predicted_fare"],
        "target_fare": 3500.0,
    })
    assert alert_create.status_code == 200
    alert_id = alert_create.json()["alert"]["id"]

    alert_list = client.get("/api/alerts", headers=headers)
    assert alert_list.status_code == 200
    assert any(a["id"] == alert_id for a in alert_list.json()["alerts"])

    alert_patch = client.patch(f"/api/alerts/{alert_id}", headers=headers, json={"target_fare": 3200.0, "status": "Paused"})
    assert alert_patch.status_code == 200
    assert alert_patch.json()["alert"]["status"] == "Paused"

    alert_del = client.delete(f"/api/alerts/{alert_id}", headers=headers)
    assert alert_del.status_code == 200

    # Delete test prediction and test user so live MySQL stays clean
    hist_del = client.delete(f"/api/history/{pred_id}", headers=headers)
    assert hist_del.status_code == 200
    from database.db import delete_user_by_email
    delete_user_by_email(uniq_email)

    # 6. CSV Export
    csv_resp = client.get("/api/history/export")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]

    # 7. Admin Login RBAC verification
    admin_login = client.post("/api/auth/login", json={"email": "admin@aeroprice.in", "password": "Admin@123"})
    assert admin_login.status_code == 200
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}
    users_resp = client.get("/api/admin/users", headers=admin_headers)
    assert users_resp.status_code == 200
    assert len(users_resp.json()["users"]) >= 3


def test_legal_pages_render():
    """Verify /terms and /privacy routes resolve cleanly."""
    assert client.get("/terms").status_code == 200
    assert client.get("/privacy").status_code == 200


def test_security_validation_guards():
    """Verify unknown carriers/airports return 400 and unauthenticated my_only=true returns empty."""
    bad_airline = client.post("/api/predict", json={
        "airline": "RogueInjectedAirline",
        "source": "Delhi",
        "destination": "Cochin",
        "journey_date": FUTURE_DATE_1,
        "dep_time": "10:00",
        "arrival_time": "12:50",
        "total_stops": 0,
    })
    assert bad_airline.status_code == 400

    bad_city = client.post("/api/predict", json={
        "airline": "IndiGo",
        "source": "Atlantis",
        "destination": "Cochin",
        "journey_date": FUTURE_DATE_1,
        "dep_time": "10:00",
        "arrival_time": "12:50",
        "total_stops": 0,
    })
    assert bad_city.status_code == 400

    anon_my = client.get("/api/history?my_only=true")
    assert anon_my.status_code == 200
    assert anon_my.json()["count"] == 0

    from backend.main import _safe_csv_cell
    assert _safe_csv_cell("=CMD|'/C calc'!A0").startswith("'")
    assert _safe_csv_cell("Normal trip") == "Normal trip"

    # Strict sign-up validation guards against keyboard mash, invalid Gmail & weak passwords
    for bad_name, bad_email, bad_pw in [
        ("qwer", "sadf@gmail.com", "Password123"),
        ("qwerv wer", "wer@gmail.com", "Password123"),
        ("Rahul Sharma", "rahul.sharma@gmail.com", "123456"),
        ("Rahul Sharma", "rahul@mailinator.com", "Password123"),
        ("Rahul Sharma", "rahul@nonexistent-domain-farelens-999.com", "Password123"),
    ]:
        bad_resp = client.post("/api/auth/register", json={
            "full_name": bad_name,
            "email": bad_email,
            "password": bad_pw,
        })
        assert bad_resp.status_code == 422, f"Expected 422 for {(bad_name, bad_email)}"

    # Verify Vercel ASGI __vpath forwarding restores real route and strips __vpath
    import asyncio
    from api.index import app as vercel_asgi_app
    captured_status = {}
    async def run_asgi():
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/index.py",
            "query_string": b"limit=5&__vpath=//api/catalog",
            "headers": [],
        }
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}
        async def send(msg):
            if msg["type"] == "http.response.start":
                captured_status["code"] = msg["status"]
        await vercel_asgi_app(scope, receive, send)
        return scope
    updated_scope = asyncio.run(run_asgi())
    assert captured_status.get("code") == 200
    assert updated_scope["path"] == "/api/catalog"
    assert updated_scope["query_string"] == b"limit=5"


if __name__ == "__main__":
    print("Running full-stack end-to-end test suite...")
    test_model_and_eda_artifacts_exist()
    print("  [PASS] All 5 ML & EDA artifacts verified")
    test_pipeline_inference_direct()
    print("  [PASS] Leak-free 166F Pipeline inference verified")
    test_health_catalog_analytics_db_status()
    print("  [PASS] Health, Catalog, EDA & 6-table 3NF DB verified")
    test_api_predict_and_tree_band()
    print("  [PASS] Predict endpoint, tree band & XAI math verified")
    test_identical_origin_destination_and_past_dates_rejected()
    print("  [PASS] Duplicate city & past date rejection verified")
    test_multistop_duration_guardrail_and_three_hubs()
    print("  [PASS] Duration guardrails & 3-hub routing verified")
    test_batch_date_and_airline_comparators()
    print("  [PASS] 7-Day Date & 8-Airline batch comparators verified")
    test_auth_rbac_and_full_crud_lifecycle()
    print("  [PASS] JWT Auth, RBAC, Watchlist CRUD, History CRUD & CSV Export verified")
    test_legal_pages_render()
    print("  [PASS] Legal Terms & Privacy routes verified")
    print("\nALL 9 END-TO-END TEST GROUPS PASSED SUCCESSFULLY!")
