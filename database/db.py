"""
Database Management Module — MongoDB Atlas (Cloud Live)
Target Database: flight_fare_db (Normalized Reference Collections + Atomic Counters)
Driver: PyMongo
"""

import os
import re
import json
import hashlib
from types import SimpleNamespace
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from pymongo import MongoClient, ReturnDocument, DESCENDING, ASCENDING
from pymongo.errors import DuplicateKeyError
from backend.security import load_local_env

try:
    import certifi
except ImportError:
    certifi = None

load_local_env()

MONGODB_URI = os.getenv("MONGODB_URI", "").strip()
MONGODB_DB = os.getenv("MONGODB_DB", "flight_fare_db").strip()

if not MONGODB_URI:
    raise RuntimeError(
        "MONGODB_URI environment variable is missing. Configure .env locally or Vercel Environment Variables."
    )

_client_kwargs: Dict[str, Any] = {
    "serverSelectionTimeoutMS": 8000,
    "connectTimeoutMS": 8000,
    "socketTimeoutMS": 15000,
}
_uri_lower = MONGODB_URI.lower()
if certifi is not None and ("mongodb+srv://" in _uri_lower or "tls=true" in _uri_lower or "ssl=true" in _uri_lower):
    _client_kwargs["tlsCAFile"] = certifi.where()

client = MongoClient(MONGODB_URI, **_client_kwargs)
db = client[MONGODB_DB]

# Verify Atlas connectivity on startup (check counters once cleanly without extra ping round-trip)
_seed_marker = db.counters.find_one({"_id": "__schema_seeded_v2__"})
active_db_type = "MongoDB Atlas (Cloud Live)"

CITY_TO_CODE = {
    "Banglore": "BLR",
    "Bangalore": "BLR",
    "Delhi": "DEL",
    "New Delhi": "DEL",
    "Kolkata": "CCU",
    "Chennai": "MAA",
    "Mumbai": "BOM",
    "Cochin": "COK",
    "Hyderabad": "HYD",
}


def _next_seq(name: str) -> int:
    doc = db.counters.find_one_and_update(
        {"_id": name},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


def _normalize_role(role: str) -> str:
    r = (role or "Traveler").strip().lower()
    if r == "admin":
        return "Admin"
    if r == "analyst":
        return "Analyst"
    return "Traveler"


def _fmt_dt(dt_val: Any) -> str:
    if isinstance(dt_val, datetime):
        return dt_val.strftime("%Y-%m-%d %H:%M:%S")
    return str(dt_val) if dt_val else ""


def seed_master_data(force: bool = False):
    """Idempotently ensures master collections, unique indexes, and demo accounts exist in flight_fare_db."""
    if not force and (
        db.airports_master.estimated_document_count() >= 7
        and db.airlines_master.estimated_document_count() >= 12
        and db.users.estimated_document_count() >= 3
    ):
        return

    from backend.security import hash_password

    db.airports_master.create_index([("airport_code", ASCENDING)], unique=True)
    db.airlines_master.create_index([("airline_name", ASCENDING)], unique=True)
    db.airlines_master.create_index([("carrier_code", ASCENDING)], unique=True)
    db.users.create_index([("email", ASCENDING)], unique=True)
    db.users.create_index([("id", ASCENDING)], unique=True)
    db.flight_predictions.create_index([("id", DESCENDING)])
    db.flight_predictions.create_index([("user_id", ASCENDING), ("id", DESCENDING)])
    db.fare_alerts.create_index([("id", DESCENDING)])
    db.fare_alerts.create_index([("user_id", ASCENDING), ("id", DESCENDING)])

    airports = [
        ("BLR", "Banglore", "Karnataka"),
        ("DEL", "Delhi", "National Capital Region"),
        ("CCU", "Kolkata", "West Bengal"),
        ("MAA", "Chennai", "Tamil Nadu"),
        ("BOM", "Mumbai", "Maharashtra"),
        ("COK", "Cochin", "Kerala"),
        ("HYD", "Hyderabad", "Telangana"),
    ]
    for code, city, state in airports:
        try:
            if not db.airports_master.find_one({"airport_code": code}):
                db.airports_master.insert_one({
                    "airport_code": code,
                    "city_name": city,
                    "state_name": state,
                    "is_active": True,
                    "created_at": datetime.now(timezone.utc),
                })
        except DuplicateKeyError:
            pass

    airlines = [
        ("IndiGo", "6E", "Low-Cost Carrier"),
        ("Air India", "AI", "Full-Service"),
        ("Jet Airways", "9W", "Full-Service (Historical 2019)"),
        ("SpiceJet", "SG", "Low-Cost Carrier"),
        ("Multiple carriers", "MC", "Interline"),
        ("Vistara", "UK", "Full-Service"),
        ("Air Asia", "I5", "Low-Cost Carrier"),
        ("GoAir", "G8", "Low-Cost (Historical 2019)"),
        ("Multiple carriers Premium economy", "MC-PE", "Premium Economy"),
        ("Jet Airways Business", "9W-BUS", "Business Class"),
        ("Vistara Premium economy", "UK-PE", "Premium Economy"),
        ("Trujet", "2T", "Regional (Historical 2019)"),
    ]
    for name, code, tier in airlines:
        try:
            if not db.airlines_master.find_one({"airline_name": name}):
                aid = _next_seq("airlines_master")
                db.airlines_master.insert_one({
                    "airline_id": aid,
                    "airline_name": name,
                    "carrier_code": code,
                    "airline_tier": tier,
                    "is_active": True,
                    "created_at": datetime.now(timezone.utc),
                })
        except DuplicateKeyError:
            pass

    # Seed Demo Accounts if enabled (defaults true for academic demo readiness, set ENABLE_DEMO_ACCOUNTS=false in strict prod)
    if os.getenv("ENABLE_DEMO_ACCOUNTS", "true").lower() == "true":
        demo_users = [
            ("Vinay Cheekati (Traveler Demo)", "traveler@aeroprice.in", "Traveler@123", "Traveler"),
            ("Lokesh Bommineni (Analyst Demo)", "analyst@aeroprice.in", "Analyst@123", "Analyst"),
            ("Admin Evaluator (RBAC Demo)", "admin@aeroprice.in", "Admin@123", "Admin"),
        ]
        for full_name, email, raw_pw, role in demo_users:
            try:
                if not db.users.find_one({"email": email}):
                    uid = _next_seq("users")
                    db.users.insert_one({
                        "id": uid,
                        "full_name": full_name,
                        "email": email,
                        "password_hash": hash_password(raw_pw),
                        "role": role,
                        "is_active": True,
                        "created_at": datetime.now(timezone.utc),
                    })
            except DuplicateKeyError:
                pass

    db.counters.update_one(
        {"_id": "__schema_seeded_v2__"},
        {"$set": {"seeded_at": datetime.now(timezone.utc)}},
        upsert=True,
    )


def sync_benchmarks_to_db(metrics_dict: Dict[str, Any], feature_count: int = 166, force: bool = False):
    """Upserts ML benchmark metrics into the MongoDB model_benchmarks collection."""
    if not metrics_dict:
        return
    sig = hashlib.sha256(
        json.dumps({"metrics": metrics_dict, "features": feature_count}, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    if not force:
        existing = db.counters.find_one({"_id": "__benchmarks_sig__"})
        if existing and existing.get("sig") == sig and db.model_benchmarks.find_one({}, {"_id": 1}) is not None:
            return
    for model_name, vals in metrics_dict.items():
        db.model_benchmarks.update_one(
            {"model_name": model_name},
            {
                "$set": {
                    "model_name": model_name,
                    "r2_score": float(vals.get("R2_Score", 0.0)),
                    "mae": float(vals.get("MAE", 0.0)),
                    "rmse": float(vals.get("RMSE", 0.0)),
                    "cv_r2_mean": vals.get("CV_R2_Mean"),
                    "cv_r2_std": vals.get("CV_R2_Std"),
                    "feature_count": feature_count,
                    "is_selected": bool(vals.get("Selected", False)),
                    "evaluated_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )
    db.counters.update_one(
        {"_id": "__benchmarks_sig__"},
        {"$set": {"sig": sig, "updated_at": datetime.now(timezone.utc)}},
        upsert=True,
    )


# ---- User & Auth CRUD ----

def _to_user_obj(doc: Optional[dict]) -> Optional[SimpleNamespace]:
    if not doc:
        return None
    return SimpleNamespace(
        id=int(doc["id"]),
        full_name=doc["full_name"],
        email=doc["email"],
        password_hash=doc["password_hash"],
        role=_normalize_role(doc.get("role", "Traveler")),
        is_active=bool(doc.get("is_active", True)),
    )


def get_user_by_email(email: str) -> Optional[SimpleNamespace]:
    doc = db.users.find_one({"email": email.lower().strip()})
    return _to_user_obj(doc)


def get_user_by_id(user_id: int) -> Optional[SimpleNamespace]:
    doc = db.users.find_one({"id": int(user_id)})
    return _to_user_obj(doc)


def create_user(full_name: str, email: str, password_hash: str, role: str = "Traveler") -> Dict[str, Any]:
    uid = _next_seq("users")
    norm_role = _normalize_role(role)
    doc = {
        "id": uid,
        "full_name": full_name.strip(),
        "email": email.lower().strip(),
        "password_hash": password_hash,
        "role": norm_role,
        "is_active": True,
        "created_at": datetime.now(timezone.utc),
    }
    db.users.insert_one(doc)
    return {"id": uid, "full_name": doc["full_name"], "email": doc["email"], "role": norm_role}


def list_all_users() -> List[Dict[str, Any]]:
    rows = list(db.users.find({}, {"_id": 0, "password_hash": 0}).sort("id", ASCENDING).limit(200))
    return [
        {
            "id": int(r["id"]),
            "full_name": r["full_name"],
            "email": r["email"],
            "role": _normalize_role(r.get("role", "Traveler")),
            "is_active": bool(r.get("is_active", True)),
            "created_at": _fmt_dt(r.get("created_at")),
        }
        for r in rows
    ]


def update_user_role(user_id: int, new_role: str) -> Optional[Dict[str, Any]]:
    norm_role = _normalize_role(new_role)
    updated = db.users.find_one_and_update(
        {"id": int(user_id)},
        {"$set": {"role": norm_role}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        return None
    return {
        "id": int(updated["id"]),
        "full_name": updated["full_name"],
        "email": updated["email"],
        "role": norm_role,
    }


# ---- Master Catalog CRUD ----

def get_airports_list() -> List[Dict[str, Any]]:
    rows = list(db.airports_master.find({"is_active": True}, {"_id": 0}).sort("city_name", ASCENDING))
    return [
        {"airport_code": r["airport_code"], "city_name": r["city_name"], "state_name": r.get("state_name", "")}
        for r in rows
    ]


def get_airlines_list() -> List[Dict[str, Any]]:
    rows = list(db.airlines_master.find({"is_active": True}, {"_id": 0}).sort("airline_name", ASCENDING))
    return [
        {
            "id": int(r.get("airline_id") or r.get("id", 0)),
            "airline_name": r["airline_name"],
            "carrier_code": r.get("carrier_code", ""),
            "tier": r.get("airline_tier") or r.get("tier", "Standard"),
        }
        for r in rows
    ]


def add_airline_to_master(airline_name: str, carrier_code: str, tier: str = "Low-Cost Carrier") -> Dict[str, Any]:
    name_clean = airline_name.strip()
    code_clean = carrier_code.strip().upper()
    if db.airlines_master.find_one({"$or": [{"airline_name": name_clean}, {"carrier_code": code_clean}]}):
        raise ValueError("Airline or carrier code already exists")
    aid = _next_seq("airlines_master")
    doc = {
        "airline_id": aid,
        "airline_name": name_clean,
        "carrier_code": code_clean,
        "airline_tier": tier.strip() or "Standard",
        "is_active": True,
        "created_at": datetime.now(timezone.utc),
    }
    db.airlines_master.insert_one(doc)
    return {
        "id": aid,
        "airline_name": name_clean,
        "carrier_code": code_clean,
        "tier": doc["airline_tier"],
    }


# ---- Prediction Audit Log CRUD ----

def save_prediction_log(
    airline: str,
    source: str,
    destination: str,
    route_path: str,
    additional_info: str,
    journey_date: str,
    dep_time: str,
    arrival_time: str,
    duration_mins: int,
    total_stops: int,
    calibration_factor: float,
    predicted_fare: float,
    band_low: float,
    band_high: float,
    fare_category: str = "Standard",
    model_name: str = "RandomForest_166F_Tuned",
    user_id: Optional[int] = None,
    notes: Optional[str] = None,
) -> int:
    airline_doc = db.airlines_master.find_one({"airline_name": airline, "is_active": True})
    if not airline_doc:
        raise ValueError(f"Unknown or inactive airline carrier: '{airline}'")

    aid = int(airline_doc.get("airline_id") or airline_doc.get("id", 1))
    src_code = CITY_TO_CODE.get(source)
    dst_code = CITY_TO_CODE.get(destination)
    if not src_code or not dst_code:
        raise ValueError("Unsupported origin or destination city.")

    pred_id = _next_seq("flight_predictions")
    db.flight_predictions.insert_one({
        "id": pred_id,
        "user_id": int(user_id) if user_id is not None else None,
        "airline_id": aid,
        "source_code": src_code,
        "dest_code": dst_code,
        "route_str": route_path,
        "additional_info": additional_info,
        "journey_date": journey_date,
        "dep_time": dep_time,
        "arrival_time": arrival_time,
        "duration_mins": int(duration_mins),
        "total_stops": int(total_stops),
        "calibration_factor": float(calibration_factor),
        "predicted_fare": round(float(predicted_fare), 2),
        "fare_lower": round(float(band_low), 2),
        "fare_upper": round(float(band_high), 2),
        "fare_category": fare_category,
        "model_name": model_name,
        "notes": notes.strip() if notes and notes.strip() else "",
        "created_at": datetime.now(timezone.utc),
    })
    return pred_id


def fetch_predictions(
    limit: int = 30,
    search: Optional[str] = None,
    airline: Optional[str] = None,
    user_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    airlines_by_id = {
        int(a.get("airline_id") or a.get("id", 0)): a["airline_name"]
        for a in db.airlines_master.find({}, {"_id": 0})
    }
    airports_by_code = {
        a["airport_code"]: a["city_name"]
        for a in db.airports_master.find({}, {"_id": 0})
    }

    query: Dict[str, Any] = {}
    if airline:
        matching_ids = [aid for aid, aname in airlines_by_id.items() if aname == airline]
        query["airline_id"] = {"$in": matching_ids}
    if user_id is not None:
        query["user_id"] = int(user_id)
    if search and search.strip():
        escaped = re.escape(search.strip())
        regex = {"$regex": escaped, "$options": "i"}
        matching_air_ids = [aid for aid, aname in airlines_by_id.items() if re.search(escaped, aname, re.I)]
        or_filters = [
            {"route_str": regex},
            {"route_path": regex},
            {"notes": regex},
            {"source_code": regex},
            {"dest_code": regex},
        ]
        if matching_air_ids:
            or_filters.append({"airline_id": {"$in": matching_air_ids}})
        query["$or"] = or_filters

    rows = list(db.flight_predictions.find(query, {"_id": 0}).sort("id", DESCENDING).limit(int(limit)))

    # Fetch only referenced user IDs instead of full users collection
    ref_uids = list({int(r["user_id"]) for r in rows if r.get("user_id") is not None})
    users_by_id = {}
    if ref_uids:
        users_by_id = {
            int(u["id"]): u["full_name"]
            for u in db.users.find({"id": {"$in": ref_uids}}, {"_id": 0, "id": 1, "full_name": 1})
        }

    results = []
    for r in rows:
        uid = r.get("user_id")
        aid = int(r.get("airline_id", 0))
        src_code = r.get("source_code", "--")
        dst_code = r.get("dest_code", "--")
        full_name = users_by_id.get(uid, "guest") if uid is not None else "guest"
        results.append({
            "id": int(r["id"]),
            "user_id": uid,
            "user_label": full_name.split("(")[0].strip() if full_name != "guest" else "guest",
            "airline": airlines_by_id.get(aid, "--"),
            "source_code": src_code,
            "dest_code": dst_code,
            "source": airports_by_code.get(src_code, src_code),
            "destination": airports_by_code.get(dst_code, dst_code),
            "route_path": r.get("route_str") or r.get("route_path") or f"{src_code} → {dst_code}",
            "additional_info": r.get("additional_info", "No info"),
            "journey_date": r.get("journey_date", ""),
            "dep_time": r.get("dep_time", ""),
            "arrival_time": r.get("arrival_time", ""),
            "duration_mins": int(r.get("duration_mins", 0)),
            "total_stops": int(r.get("total_stops", 0)),
            "calibration_factor": float(r.get("calibration_factor", 1.0)),
            "predicted_fare": float(r.get("predicted_fare", 0.0)),
            "band_low": float(r.get("fare_lower") or r.get("band_low") or 0.0),
            "band_high": float(r.get("fare_upper") or r.get("band_high") or 0.0),
            "fare_category": r.get("fare_category", "Standard"),
            "notes": r.get("notes") or "",
            "created_at": _fmt_dt(r.get("created_at")),
        })
    return results


def update_prediction_note(prediction_id: int, notes: str, acting_user: dict) -> Optional[Dict[str, Any]]:
    rec = db.flight_predictions.find_one({"id": int(prediction_id)})
    if not rec:
        return None
    if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
        raise PermissionError("You can only edit notes on your own predictions.")
    clean_note = notes.strip() if notes and notes.strip() else ""
    db.flight_predictions.update_one({"id": int(prediction_id)}, {"$set": {"notes": clean_note}})
    return {"id": int(prediction_id), "notes": clean_note}


def delete_prediction_record(prediction_id: int, acting_user: dict) -> bool:
    rec = db.flight_predictions.find_one({"id": int(prediction_id)})
    if not rec:
        return False
    if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
        raise PermissionError("You can only delete your own predictions.")
    db.flight_predictions.delete_one({"id": int(prediction_id)})
    return True


# ---- Price Watchlist Alerts CRUD (db.fare_alerts) ----

def create_price_alert(
    user_id: int,
    airline_name: str,
    source: str,
    destination: str,
    journey_date: str,
    estimated_fare: float,
    target_fare: float,
    prediction_id: Optional[int] = None,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    airline_doc = db.airlines_master.find_one({"airline_name": airline_name, "is_active": True})
    if not airline_doc:
        raise ValueError(f"Unknown or inactive airline carrier: '{airline_name}'")
    aid = int(airline_doc.get("airline_id") or airline_doc.get("id", 1))

    src_code = CITY_TO_CODE.get(source)
    dst_code = CITY_TO_CODE.get(destination)
    if not src_code or not dst_code:
        raise ValueError("Unsupported origin or destination city.")

    status = "Target Met" if estimated_fare <= target_fare else "Active"
    alert_id = _next_seq("fare_alerts")

    doc = {
        "id": alert_id,
        "user_id": int(user_id),
        "prediction_id": int(prediction_id) if prediction_id is not None else None,
        "airline_id": aid,
        "source_code": src_code,
        "dest_code": dst_code,
        "journey_date": journey_date,
        "estimated_fare": round(float(estimated_fare), 2),
        "target_fare": round(float(target_fare), 2),
        "status": status,
        "notes": notes.strip() if notes and notes.strip() else "",
        "created_at": datetime.now(timezone.utc),
    }
    db.fare_alerts.insert_one(doc)
    return {
        "id": alert_id,
        "route": f"{src_code} → {dst_code}",
        "airline": airline_doc["airline_name"],
        "journey_date": journey_date,
        "estimated_fare": doc["estimated_fare"],
        "target_fare": doc["target_fare"],
        "status": status,
        "notes": doc["notes"],
    }


def fetch_user_alerts(user_id: int, is_admin: bool = False) -> List[Dict[str, Any]]:
    airlines_by_id = {
        int(a.get("airline_id") or a.get("id", 0)): a["airline_name"]
        for a in db.airlines_master.find({}, {"_id": 0})
    }
    query = {} if is_admin else {"user_id": int(user_id)}
    rows = list(db.fare_alerts.find(query, {"_id": 0}).sort("id", DESCENDING).limit(200))
    return [
        {
            "id": int(r["id"]),
            "user_id": r["user_id"],
            "route": f"{r.get('source_code', '--')} → {r.get('dest_code', '--')}",
            "airline": airlines_by_id.get(int(r.get("airline_id", 0)), "--"),
            "journey_date": r.get("journey_date", ""),
            "estimated_fare": float(r.get("estimated_fare", 0.0)),
            "target_fare": float(r.get("target_fare", 0.0)),
            "status": r.get("status", "Active"),
            "notes": r.get("notes") or "",
            "created_at": _fmt_dt(r.get("created_at")),
        }
        for r in rows
    ]


def update_price_alert(
    alert_id: int,
    acting_user: dict,
    target_fare: Optional[float] = None,
    status: Optional[str] = None,
    notes: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    rec = db.fare_alerts.find_one({"id": int(alert_id)})
    if not rec:
        return None
    if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
        raise PermissionError("You can only modify your own price alerts.")
    updates: Dict[str, Any] = {}
    if target_fare is not None:
        new_target = round(float(target_fare), 2)
        updates["target_fare"] = new_target
        # Auto-recalculate status unless user explicitly pauses
        if status != "Paused" and rec.get("status") != "Paused":
            est = float(rec.get("estimated_fare", 0.0))
            updates["status"] = "Target Met" if est <= new_target else "Active"
    if status is not None:
        if status not in ["Active", "Target Met", "Paused"]:
            raise ValueError("Status must be Active, Target Met, or Paused.")
        updates["status"] = status
    if notes is not None:
        updates["notes"] = notes.strip() if notes and notes.strip() else ""

    updated = rec
    if updates:
        updated = db.fare_alerts.find_one_and_update(
            {"id": int(alert_id)},
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
    return {
        "id": int(updated["id"]),
        "target_fare": float(updated["target_fare"]),
        "status": updated["status"],
        "notes": updated.get("notes") or "",
    }


def delete_price_alert(alert_id: int, acting_user: dict) -> bool:
    rec = db.fare_alerts.find_one({"id": int(alert_id)})
    if not rec:
        return False
    if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
        raise PermissionError("You can only delete your own price alerts.")
    db.fare_alerts.delete_one({"id": int(alert_id)})
    return True


def ensure_schema_validators() -> Dict[str, str]:
    """Applies MongoDB $jsonSchema validation rules and compound query indexes across collections."""
    db.flight_predictions.create_index([("user_id", ASCENDING), ("id", DESCENDING)])
    db.fare_alerts.create_index([("user_id", ASCENDING), ("id", DESCENDING)])

    schemas = {
        "users": {
            "bsonType": "object",
            "required": ["id", "full_name", "email", "password_hash", "role"],
            "properties": {
                "id": {"bsonType": ["int", "long"]},
                "full_name": {"bsonType": "string", "minLength": 2},
                "email": {"bsonType": "string", "pattern": "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"},
                "role": {"enum": ["Traveler", "Analyst", "Admin"]},
                "is_active": {"bsonType": "bool"},
            },
        },
        "flight_predictions": {
            "bsonType": "object",
            "required": ["id", "airline_id", "source_code", "dest_code", "predicted_fare"],
            "properties": {
                "id": {"bsonType": ["int", "long"]},
                "airline_id": {"bsonType": ["int", "long"]},
                "source_code": {"bsonType": "string", "minLength": 3, "maxLength": 4},
                "dest_code": {"bsonType": "string", "minLength": 3, "maxLength": 4},
                "predicted_fare": {"bsonType": ["double", "int"], "minimum": 0},
                "total_stops": {"bsonType": ["int", "long"], "minimum": 0, "maximum": 4},
            },
        },
        "fare_alerts": {
            "bsonType": "object",
            "required": ["id", "user_id", "airline_id", "target_fare", "status"],
            "properties": {
                "id": {"bsonType": ["int", "long"]},
                "user_id": {"bsonType": ["int", "long"]},
                "target_fare": {"bsonType": ["double", "int"], "minimum": 0},
                "status": {"enum": ["Active", "Target Met", "Paused"]},
            },
        },
    }
    applied = {}
    for col, schema in schemas.items():
        try:
            db.command({
                "collMod": col,
                "validator": {"$jsonSchema": schema},
                "validationLevel": "moderate",
                "validationAction": "error",
            })
            applied[col] = "validated"
        except Exception:
            applied[col] = "app_validated (collMod requires dbAdmin)"
    return applied


def get_live_route_summary(limit: int = 5) -> List[Dict[str, Any]]:
    """Aggregates top searched corridors and average predicted fares directly in MongoDB."""
    pipeline = [
        {"$group": {
            "_id": {"src": "$source_code", "dst": "$dest_code"},
            "searches": {"$sum": 1},
            "avg_fare": {"$avg": "$predicted_fare"},
        }},
        {"$sort": {"searches": -1}},
        {"$limit": limit},
    ]
    return [
        {
            "corridor": f"{d['_id']['src']} → {d['_id']['dst']}",
            "searches": int(d["searches"]),
            "avg_fare": round(float(d["avg_fare"] or 0.0), 2),
        }
        for d in db.flight_predictions.aggregate(pipeline)
    ]


def get_database_status() -> Dict[str, Any]:
    counts = {
        "users": db.users.count_documents({}),
        "airports_master": db.airports_master.count_documents({}),
        "airlines_master": db.airlines_master.count_documents({}),
        "flight_predictions": db.flight_predictions.count_documents({}),
        "fare_alerts": db.fare_alerts.count_documents({}),
        "model_benchmarks": db.model_benchmarks.count_documents({}),
    }
    return {
        "database_engine": active_db_type,
        "database_name": MONGODB_DB,
        "normalization": "MongoDB Atlas (6 Normalized Reference Collections + $jsonSchema Validators)",
        "total_logged_predictions": counts["flight_predictions"],
        "table_counts": counts,
        "live_route_summary": get_live_route_summary(),
        "schema_tables": [
            {
                "table": "users",
                "pk": "id (atomic seq)",
                "fks": "Root Stakeholder Entity",
                "cols": "full_name, email (UNIQUE), password_hash, role, created_at",
                "rows": counts["users"],
            },
            {
                "table": "airports_master",
                "pk": "airport_code",
                "fks": "Master Airport Lookup",
                "cols": "city_name, state_name, is_active",
                "rows": counts["airports_master"],
            },
            {
                "table": "airlines_master",
                "pk": "airline_id (atomic seq)",
                "fks": "Master Carrier Lookup",
                "cols": "airline_name (UNIQUE), carrier_code (UNIQUE), airline_tier",
                "rows": counts["airlines_master"],
            },
            {
                "table": "flight_predictions",
                "pk": "id (atomic seq)",
                "fks": "user_id -> users.id, airline_id -> airlines_master, source_code/dest_code -> airports_master",
                "cols": "route_str, additional_info, journey_date, duration_mins, predicted_fare, fare_lower, fare_upper, notes",
                "rows": counts["flight_predictions"],
            },
            {
                "table": "fare_alerts",
                "pk": "id (atomic seq)",
                "fks": "user_id -> users.id, prediction_id -> flight_predictions.id, airline_id, source_code, dest_code",
                "cols": "journey_date, estimated_fare, target_fare, status, notes",
                "rows": counts["fare_alerts"],
            },
            {
                "table": "model_benchmarks",
                "pk": "model_name (UNIQUE)",
                "fks": "ML Experiment Registry",
                "cols": "r2_score, mae, rmse, cv_r2_mean, feature_count, is_selected",
                "rows": counts["model_benchmarks"],
            },
        ],
        "status": "Operational",
    }
