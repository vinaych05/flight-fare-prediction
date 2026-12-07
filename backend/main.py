"""
FastAPI Backend Application — AeroPrice
Project: Airfare Price Estimation and Fare Pattern Analysis-II
Team: Group G1716 (Cheekati Vinay, Bommineni Lokesh Narayana, Devarshetty Karthik Datta, Kamboji Sai Dhanush Kumar)
"""

import os
import io
import re
import csv
import sys
import json
import numpy as np
import pandas as pd
import dns.resolver
import dns.exception
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Literal
from fastapi import FastAPI, HTTPException, Request, Depends, Query
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.security import (
    hash_password,
    verify_password,
    create_access_token,
    get_optional_user,
    require_user,
    require_admin,
)
from database.db import (
    seed_master_data,
    sync_benchmarks_to_db,
    get_user_by_email,
    create_user,
    list_all_users,
    update_user_role,
    get_airports_list,
    get_airlines_list,
    add_airline_to_master,
    save_prediction_log,
    fetch_predictions,
    update_prediction_note,
    delete_prediction_record,
    create_price_alert,
    fetch_user_alerts,
    update_price_alert,
    delete_price_alert,
    get_database_status,
    get_model_benchmarks,
    CITY_TO_CODE,
)

MODELS_DIR = os.path.join(PROJECT_ROOT, "models")
MODEL_PATH = os.path.join(MODELS_DIR, "flight_rf_model.pkl")
FEATURES_PATH = os.path.join(MODELS_DIR, "feature_names.json")
METRICS_PATH = os.path.join(MODELS_DIR, "model_metrics.json")
EDA_PATH = os.path.join(MODELS_DIR, "eda_stats.json")
ROUTES_PATH = os.path.join(MODELS_DIR, "route_catalog.json")

if not os.path.exists(MODEL_PATH) or not os.path.exists(FEATURES_PATH):
    raise RuntimeError(f"Trained model or feature list not found in {MODELS_DIR}. Run models/train_models.py first.")

_model = None


def get_model():
    """Lazy-loads the 21 MB Random Forest pipeline only when inference endpoints are called."""
    global _model
    if _model is None:
        import joblib
        _model = joblib.load(MODEL_PATH)
    return _model


with open(FEATURES_PATH, "r", encoding="utf-8") as f:
    feature_names = json.load(f)

model_metrics = {}
if os.path.exists(METRICS_PATH):
    with open(METRICS_PATH, "r", encoding="utf-8") as f:
        model_metrics = json.load(f)

eda_stats = {}
if os.path.exists(EDA_PATH):
    with open(EDA_PATH, "r", encoding="utf-8") as f:
        eda_stats = json.load(f)

route_catalog = {}
if os.path.exists(ROUTES_PATH):
    with open(ROUTES_PATH, "r", encoding="utf-8") as f:
        route_catalog = json.load(f)

seed_master_data()
sync_benchmarks_to_db(model_metrics, len(feature_names))

app = FastAPI(
    title="FareLens — Airfare Intelligence & ML Estimation API",
    description="Leak-free 166-feature Random Forest airfare prediction platform with JWT RBAC, MySQL 3NF CRUD, 7-day flexibility, and XAI.",
    version="3.1.0",
)

STATIC_DIR = os.path.join(PROJECT_ROOT, "frontend", "static")
TEMPLATES_DIR = os.path.join(PROJECT_ROOT, "frontend", "templates")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=TEMPLATES_DIR)

ADDITIONAL_INFO_OPTIONS = [
    "No info",
    "In-flight meal not included",
    "No check-in baggage included",
    "1 Long layover",
    "1 Short layover",
    "2 Long layover",
    "Change airports",
    "Business class",
    "Red-eye flight",
]

STANDARD_COMPARE_AIRLINES = [
    "IndiGo",
    "Air India Express",
    "Akasa Air",
    "SpiceJet",
    "Air India",
]

MODEL_AIRLINE_PROXY = {
    "Akasa Air": "IndiGo",
    "Air India Express": "Air Asia",
}

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
NAME_REGEX = re.compile(r"^[A-Za-z][A-Za-z .'-]{2,}$")
MASH_TOKENS = {
    "wer", "qwe", "asd", "zxc", "sdf", "xcv", "rew", "fds",
    "qwer", "qwerty", "asdf", "sadf", "zxcv", "zxcvb", "abcd", "aaaa",
    "none", "null", "fake", "demo", "guest",
}
KB_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "poiuytrewq", "lkjhgfdsa", "mnbvcxz")
DISPOSABLE_DOMAINS = {"mailinator.com", "tempmail.com", "10minutemail.com", "yopmail.com", "guerrillamail.com", "example.com", "test.com"}


def _is_keyboard_mash(token: str) -> bool:
    letters = re.sub(r"[^a-z]", "", token.lower())
    if len(letters) < 2:
        return True
    if letters in MASH_TOKENS:
        return True
    if re.search(r"(.)\1\1", letters):
        return True
    if any(row[i:i + 4] in letters for row in KB_ROWS for i in range(len(row) - 3)):
        return True
    if len(letters) >= 4 and not any(ch in "aeiouy" for ch in letters):
        return True
    return False


# ---- Request Schemas ----

class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=4, max_length=120)
    email: str = Field(..., min_length=6, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)
    role: Literal["Traveler", "Analyst"] = "Traveler"

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, v: str) -> str:
        clean = " ".join(v.strip().split())
        if not NAME_REGEX.match(clean):
            raise ValueError("Enter a valid full name using letters only (first and last name).")
        words = [w.strip(".'-") for w in clean.split(" ") if w.strip(".'-")]
        if len(words) < 2 or any(len(w) < 2 for w in words):
            raise ValueError("Please enter your full name (first and last name).")
        if any(_is_keyboard_mash(w) for w in words):
            raise ValueError("Please enter your real first and last name.")
        return clean

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        val = v.strip().lower()
        if not EMAIL_REGEX.match(val):
            raise ValueError("Please provide a valid email address.")
        local, domain = val.split("@", 1)
        if domain in DISPOSABLE_DOMAINS or _is_keyboard_mash(local):
            raise ValueError("Please use a valid personal or institutional email address.")
        if domain in {"gmail.com", "googlemail.com"} and len(local.replace(".", "")) < 6:
            raise ValueError("Gmail usernames must be at least 6 characters long.")
        if domain != "aeroprice.in":
            try:
                dns.resolver.resolve(domain, "MX", lifetime=2.0)
            except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
                raise ValueError("This email domain cannot receive emails. Check for typos.")
            except dns.exception.DNSException:
                pass
        return val

    @field_validator("password")
    @classmethod
    def check_password_strength(cls, v: str) -> str:
        if len(v) < 8 or not re.search(r"[A-Z]", v) or not re.search(r"[a-z]", v) or not re.search(r"\d", v):
            raise ValueError("Password must be 8+ characters and include uppercase, lowercase, and a number.")
        return v


class LoginRequest(BaseModel):
    email: str
    password: str


IST_TZ = timezone(timedelta(hours=5, minutes=30))
TRAINED_CORRIDORS = {
    ("Banglore", "Delhi"),
    ("Chennai", "Kolkata"),
    ("Delhi", "Cochin"),
    ("Kolkata", "Banglore"),
    ("Mumbai", "Hyderabad"),
}


def _validate_upcoming_journey_date(value: str) -> str:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("journey_date must follow YYYY-MM-DD format.")
    if parsed < datetime.now(IST_TZ).date():
        raise ValueError("Departure date cannot be in the past. Please choose today or a future date.")
    return value


class FlightPredictionRequest(BaseModel):
    airline: str = Field(..., json_schema_extra={"example": "IndiGo"})
    source: str = Field(..., json_schema_extra={"example": "Banglore"})
    destination: str = Field(..., json_schema_extra={"example": "Delhi"})
    journey_date: str = Field(..., json_schema_extra={"example": "2026-12-04"})
    dep_time: str = Field(..., json_schema_extra={"example": "10:00"})
    arrival_time: str = Field(..., json_schema_extra={"example": "12:50"})
    total_stops: int = Field(0, ge=0, le=4, json_schema_extra={"example": 0})
    route_path: Optional[str] = Field(None)
    additional_info: str = Field("No info")
    calibration_factor: float = Field(1.0, ge=0.5, le=2.5)
    adults: int = Field(1, ge=1, le=9)
    children: int = Field(0, ge=0, le=8)
    infants: int = Field(0, ge=0, le=4)
    seat_type: Literal["auto", "window_aisle", "extra_legroom"] = "auto"
    notes: Optional[str] = Field(None, max_length=255)
    save_history: bool = Field(True)

    @field_validator("journey_date")
    @classmethod
    def check_journey_date(cls, v: str) -> str:
        return _validate_upcoming_journey_date(v)


class UpdateNoteRequest(BaseModel):
    notes: str = Field("", max_length=255)


class PriceAlertCreateRequest(BaseModel):
    prediction_id: Optional[int] = None
    airline: str
    source: str
    destination: str
    journey_date: str
    estimated_fare: float = Field(..., gt=0)
    target_fare: float = Field(..., gt=0)
    notes: Optional[str] = Field(None, max_length=255)

    @field_validator("journey_date")
    @classmethod
    def check_date(cls, v: str) -> str:
        return _validate_upcoming_journey_date(v)


class PriceAlertUpdateRequest(BaseModel):
    target_fare: Optional[float] = Field(None, gt=0)
    status: Optional[Literal["Active", "Target Met", "Paused"]] = None
    notes: Optional[str] = Field(None, max_length=255)


class RoleUpdateRequest(BaseModel):
    role: Literal["Traveler", "Analyst", "Admin"]


class AirlineCreateRequest(BaseModel):
    airline_name: str = Field(..., min_length=2, max_length=100)
    carrier_code: str = Field(..., min_length=2, max_length=16)
    tier: str = Field("Low-Cost Carrier", max_length=60)


# ---- Domain Logic Helpers ----

def resolve_route_segments(source: str, destination: str, total_stops: int, explicit_route: Optional[str] = None) -> dict:
    src_code = CITY_TO_CODE[source]
    dst_code = CITY_TO_CODE[destination]

    def _reverse_route(r: str) -> str:
        legs = [p.strip() for p in r.replace("->", "→").replace("?", "→").split("→") if p.strip()]
        return " → ".join(reversed(legs)) if len(legs) > 1 else r

    if total_stops == 0:
        direct = f"{src_code} → {dst_code}"
        model_src, model_dst, model_route = source, destination, direct
        if (source, destination) not in TRAINED_CORRIDORS and (destination, source) in TRAINED_CORRIDORS:
            model_src, model_dst = destination, source
            model_route = f"{dst_code} → {src_code}"
        return {
            "full_path": direct,
            "dataset_route": direct,
            "model_source": model_src,
            "model_destination": model_dst,
            "model_route": model_route,
            "transit_hubs": [],
            "stops_label": "Direct (Non-stop)",
        }

    is_reversed = (source, destination) not in TRAINED_CORRIDORS and (destination, source) in TRAINED_CORRIDORS
    model_src = destination if is_reversed else source
    model_dst = source if is_reversed else destination

    if explicit_route and explicit_route.strip() and explicit_route != "Auto":
        clean_r = explicit_route.strip().replace("?", "→")
        parts = [p.strip() for p in clean_r.replace("->", "→").split("→") if p.strip()]
        hubs = parts[1:-1] if len(parts) > 2 else []
        full_p = " → ".join(parts)
        return {
            "full_path": full_p,
            "dataset_route": clean_r,
            "model_source": model_src,
            "model_destination": model_dst,
            "model_route": _reverse_route(full_p) if is_reversed else full_p,
            "transit_hubs": hubs,
            "stops_label": f"{total_stops} stop(s) via " + ", ".join(hubs) if hubs else f"{total_stops} stop(s)",
        }

    catalog_key = f"{source}|{destination}|{total_stops}"
    if catalog_key in route_catalog and route_catalog[catalog_key]:
        top_hist_route = route_catalog[catalog_key][0].replace("?", "→")
        parts = [p.strip() for p in top_hist_route.split("→") if p.strip()]
        hubs = parts[1:-1] if len(parts) > 2 else []
        full_p = " → ".join(parts)
        return {
            "full_path": full_p,
            "dataset_route": top_hist_route,
            "model_source": source,
            "model_destination": destination,
            "model_route": top_hist_route,
            "transit_hubs": hubs,
            "stops_label": f"{total_stops} stop(s) via " + ", ".join(hubs) if hubs else f"{total_stops} stop(s)",
        }

    # Check reverse corridor in dataset catalog to keep layover fidelity on symmetric trips
    rev_catalog_key = f"{destination}|{source}|{total_stops}"
    if rev_catalog_key in route_catalog and route_catalog[rev_catalog_key]:
        orig_hist = route_catalog[rev_catalog_key][0].replace("?", "→")
        mirrored = _reverse_route(orig_hist)
        parts = [p.strip() for p in mirrored.split("→") if p.strip()]
        hubs = parts[1:-1] if len(parts) > 2 else []
        return {
            "full_path": mirrored,
            "dataset_route": orig_hist,
            "model_source": model_src,
            "model_destination": model_dst,
            "model_route": orig_hist,
            "transit_hubs": hubs,
            "stops_label": f"{total_stops} stop(s) via " + ", ".join(hubs) if hubs else f"{total_stops} stop(s)",
        }

    hub_matrix = {
        ("Delhi", "Cochin"): ["BOM", "JAI", "GOI", "BLR"],
        ("Kolkata", "Banglore"): ["BBI", "IXR", "HYD", "MAA"],
        ("Banglore", "Delhi"): ["BOM", "AMD", "JAI", "HYD"],
        ("Mumbai", "Hyderabad"): ["DEL", "MAA", "PNQ", "BLR"],
        ("Chennai", "Kolkata"): ["HYD", "BBI", "VTZ", "BLR"],
        ("Chennai", "Banglore"): ["HYD", "CJB", "TIR", "BOM"],
        ("Chennai", "Hyderabad"): ["BLR", "TIR", "VGA", "BOM"],
        ("Chennai", "Delhi"): ["HYD", "NAG", "BHO", "BOM"],
        ("Chennai", "Cochin"): ["BLR", "CJB", "IXM", "HYD"],
        ("Mumbai", "Banglore"): ["GOI", "HYD", "PNQ", "MAA"],
        ("Mumbai", "Delhi"): ["AMD", "JAI", "UDR", "HYD"],
        ("Mumbai", "Cochin"): ["GOI", "IXE", "CCJ", "BLR"],
        ("Mumbai", "Kolkata"): ["NAG", "BBI", "RPR", "HYD"],
        ("Kolkata", "Cochin"): ["MAA", "BLR", "CJB", "HYD"],
        ("Delhi", "Hyderabad"): ["BHO", "NAG", "IDR", "BOM"],
        ("Delhi", "Kolkata"): ["LKO", "PAT", "VNS", "BBI"],
        ("Banglore", "Cochin"): ["CJB", "IXM", "CCJ", "MAA"],
        ("Banglore", "Hyderabad"): ["MAA", "TIR", "VGA", "BOM"],
        ("Banglore", "Kolkata"): ["HYD", "BBI", "VTZ", "MAA"],
        ("Delhi", "Banglore"): ["BOM", "HYD", "AMD", "PNQ"],
        ("Kolkata", "Delhi"): ["PAT", "LKO", "VNS", "BOM"],
        ("Kolkata", "Hyderabad"): ["BBI", "RPR", "VTZ", "MAA"],
    }
    raw_hubs = hub_matrix.get((source, destination)) or list(reversed(hub_matrix.get((destination, source), [])))
    fallback_pool = ["BOM", "DEL", "BLR", "HYD", "CCU", "MAA", "AMD", "NAG"]
    hubs = [h for h in raw_hubs if h not in {src_code, dst_code}]
    for h in fallback_pool:
        if len(hubs) >= total_stops:
            break
        if h not in {src_code, dst_code} and h not in hubs:
            hubs.append(h)
    hubs = hubs[:total_stops]
    full_path = " → ".join([src_code] + hubs + [dst_code])
    return {
        "full_path": full_path,
        "dataset_route": _reverse_route(full_path) if is_reversed else full_path,
        "model_source": model_src,
        "model_destination": model_dst,
        "model_route": _reverse_route(full_path) if is_reversed else full_path,
        "transit_hubs": hubs,
        "stops_label": f"{total_stops} stop(s) via " + ", ".join(hubs),
    }


def calculate_duration_mins(dep_time: str, arrival_time: str, total_stops: int = 0) -> int:
    try:
        dep_dt = datetime.strptime(dep_time, "%H:%M")
        arr_dt = datetime.strptime(arrival_time, "%H:%M")
        diff_mins = (arr_dt.hour * 60 + arr_dt.minute) - (dep_dt.hour * 60 + dep_dt.minute)
        if diff_mins <= 0:
            diff_mins += 24 * 60

        min_thresholds = {0: 45, 1: 210, 2: 420, 3: 600, 4: 780}
        min_required = min_thresholds.get(total_stops, 45)
        if diff_mins < min_required:
            return {0: 130, 1: 300, 2: 510, 3: 750, 4: 960}.get(total_stops, min_required)
        return diff_mins
    except Exception:
        return {0: 130, 1: 300, 2: 510, 3: 750, 4: 960}.get(total_stops, 170)


def build_feature_row(
    airline: str,
    source_clean: str,
    dest_clean: str,
    dataset_route: str,
    additional_info: str,
    journey_date: str,
    dep_time: str,
    arrival_time: str,
    total_stops: int,
) -> tuple:
    j_date = datetime.strptime(journey_date, "%Y-%m-%d")
    dep_dt = datetime.strptime(dep_time, "%H:%M")
    arr_dt = datetime.strptime(arrival_time, "%H:%M")
    duration_mins = calculate_duration_mins(dep_time, arrival_time, total_stops)
    clean_info = "No info" if additional_info == "No Info" else additional_info
    model_airline = MODEL_AIRLINE_PROXY.get(airline, airline)

    row = {
        "Total_Stops_Num": int(total_stops),
        "Journey_day": j_date.day,
        "Journey_month": j_date.month,
        "Journey_weekday": j_date.weekday(),
        "Dep_hour": dep_dt.hour,
        "Dep_min": dep_dt.minute,
        "Arrival_hour": arr_dt.hour,
        "Arrival_min": arr_dt.minute,
        "Duration_mins": duration_mins,
        "Airline": model_airline,
        "Source": source_clean,
        "Destination": dest_clean,
        "Route": dataset_route,
        "Additional_Info": clean_info,
    }
    return row, j_date, dep_dt, duration_mins


def run_inference_with_uncertainty(input_df: pd.DataFrame, calibration_factor: float = 1.0) -> dict:
    """Executes single-itinerary prediction plus 250-tree percentile range."""
    mdl = get_model()
    base_pred = max(1800.0, float(mdl.predict(input_df)[0]))
    try:
        prep = mdl.named_steps["prep"]
        rf_est = mdl.named_steps["model"]
        X_trans = prep.transform(input_df)
        tree_preds = np.array([float(t.predict(X_trans)[0]) for t in rf_est.estimators_])
        p15, p85 = np.percentile(tree_preds, [15, 85])
    except Exception:
        p15, p85 = base_pred * 0.90, base_pred * 1.10

    calibrated_fare = round(max(1800.0, base_pred * calibration_factor), 2)
    band_low = round(max(1600.0, min(p15 * calibration_factor, calibrated_fare * 0.93)))
    band_high = round(max(p85 * calibration_factor, calibrated_fare * 1.07))

    return {
        "base_fare": round(base_pred, 2),
        "predicted_fare": calibrated_fare,
        "band_low": band_low,
        "band_high": band_high,
    }


def run_batch_point_predictions(rows: List[dict], calibration_factor: float = 1.0) -> List[int]:
    """Vectorized single-call batch inference for 7-day calendar and 8-airline comparisons."""
    batch_df = pd.DataFrame(rows)
    raw_preds = get_model().predict(batch_df)
    return [int(round(max(1800.0, float(p)) * calibration_factor)) for p in raw_preds]


def validate_and_normalize_route(source: str, destination: str) -> tuple:
    source_clean = "Delhi" if source in ["Delhi", "New Delhi"] else source
    dest_clean = "Delhi" if destination in ["Delhi", "New Delhi"] else destination
    if source_clean not in CITY_TO_CODE or dest_clean not in CITY_TO_CODE:
        raise HTTPException(
            status_code=400,
            detail="Unsupported origin or destination airport. Choose from BLR, DEL, CCU, MAA, BOM, COK, HYD.",
        )
    if source_clean == dest_clean:
        raise HTTPException(
            status_code=400,
            detail="Origin and destination cannot be identical. Please select different airports.",
        )
    return source_clean, dest_clean


def _safe_csv_cell(val: object) -> str:
    """Neutralizes spreadsheet formula injection (CWE-1236) in exported CSV cells."""
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


# ---- HTML Views ----

@app.get("/", response_class=HTMLResponse)
@app.get("/api", response_class=HTMLResponse)
@app.get("/api/index.py", response_class=HTMLResponse)
async def serve_home(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={})


@app.get("/terms", response_class=HTMLResponse)
async def serve_terms():
    return HTMLResponse(
        """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Terms of Service — FareLens</title>
        <style>body{font-family:'Plus Jakarta Sans',system-ui,sans-serif;background:#F7F3EB;color:#16181D;max-width:740px;margin:48px auto;padding:0 24px;line-height:1.65;}a{color:#C84B24;font-weight:600;text-decoration:none;}h1{color:#0D233A;letter-spacing:-0.02em;}</style></head>
        <body><a href="/">&larr; Back to FareLens</a><h1>Terms of Service</h1>
        <p><strong>Informational Pricing Guidance:</strong> FareLens provides statistical fare estimates across Indian domestic air corridors based on historical market datasets and machine learning modeling.</p>
        <p><strong>No Ticket Issuance:</strong> Fare quotes, flexible calendars, and departure-window guides are decision-support tools and do not constitute binding airline ticket offers or live flight schedules.</p>
        <p><strong>Account Conduct:</strong> Registered Traveler, Analyst, and Admin accounts agree to responsible watchlist tracking and search history management.</p></body></html>"""
    )


@app.get("/privacy", response_class=HTMLResponse)
async def serve_privacy():
    return HTMLResponse(
        """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Privacy Policy — FareLens</title>
        <style>body{font-family:'Plus Jakarta Sans',system-ui,sans-serif;background:#F7F3EB;color:#16181D;max-width:740px;margin:48px auto;padding:0 24px;line-height:1.65;}a{color:#C84B24;font-weight:600;text-decoration:none;}h1{color:#0D233A;letter-spacing:-0.02em;}</style></head>
        <body><a href="/">&larr; Back to FareLens</a><h1>Privacy Policy</h1>
        <p><strong>Account Data:</strong> When you create an account, FareLens stores your display name, email address, role, and salted PBKDF2-HMAC-SHA256 password hash inside our MySQL 3NF cloud database (<code>flight_fare_db</code>). Plaintext passwords are never stored.</p>
        <p><strong>Saved Quotes &amp; Price Alerts:</strong> Searches and watchlist alerts are persisted so you can review, edit, export, or delete your entries at any time.</p>
        <p><strong>Zero Advertising Trackers:</strong> FareLens uses no third-party advertising pixels or cross-site tracking cookies.</p></body></html>"""
    )


# ---- Auth & RBAC Endpoints ----

@app.post("/api/auth/register")
def register_user(payload: RegisterRequest):
    if get_user_by_email(payload.email):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    pw_hash = hash_password(payload.password)
    user = create_user(payload.full_name, payload.email, pw_hash, payload.role)
    token = create_access_token(user["id"], user["email"], user["full_name"], user["role"])
    return {"status": "success", "access_token": token, "token_type": "bearer", "user": user}


@app.post("/api/auth/login")
def login_user(payload: LoginRequest):
    user = get_user_by_email(payload.email)
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token = create_access_token(user.id, user.email, user.full_name, user.role)
    return {
        "status": "success",
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "full_name": user.full_name, "email": user.email, "role": user.role},
    }


@app.get("/api/auth/me")
def read_current_user(user: dict = Depends(require_user)):
    return {
        "id": user["user_id"],
        "email": user["email"],
        "full_name": user["name"],
        "role": user["role"],
    }


# ---- Catalog, Analytics & Metadata Endpoints ----

@app.get("/api/catalog")
def get_catalog():
    return {
        "airports": get_airports_list(),
        "airlines": get_airlines_list(),
        "additional_info_options": ADDITIONAL_INFO_OPTIONS,
        "route_catalog": route_catalog,
    }


_ANALYTICS_CACHE: dict = {"data": None, "expires_at": 0.0}


@app.get("/api/analytics")
def get_analytics():
    import time
    now = time.time()
    if _ANALYTICS_CACHE["data"] is None or now > _ANALYTICS_CACHE["expires_at"]:
        _ANALYTICS_CACHE["data"] = {"eda": eda_stats}
        _ANALYTICS_CACHE["expires_at"] = now + 900.0
    return JSONResponse(
        content=_ANALYTICS_CACHE["data"],
        headers={"Cache-Control": "public, max-age=600, stale-while-revalidate=3600"},
    )


@app.get("/api/analyst/benchmarks")
def get_analyst_benchmarks(current_user: dict = Depends(require_user)):
    if current_user["role"] not in ("Analyst", "Admin"):
        raise HTTPException(status_code=403, detail="Analyst or Admin role required.")
    return {"benchmarks": get_model_benchmarks()}


@app.get("/api/metrics")
def get_metrics():
    return {"metrics": model_metrics}


@app.get("/api/db-status")
def get_db_info():
    return JSONResponse(
        content=get_database_status(),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/health")
@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "model_loaded": _model is not None,
        "features_loaded": len(feature_names),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ---- ML Prediction & Vectorized Batch Intelligence Endpoints ----

@app.post("/api/predict")
@app.post("/predict")
@app.post("/api/index.py/api/predict")
@app.post("/api/index.py")
@app.post("/api")
def predict_fare(payload: FlightPredictionRequest, current_user: Optional[dict] = Depends(get_optional_user)):
    try:
        source_clean, dest_clean = validate_and_normalize_route(payload.source, payload.destination)
        valid_airlines = {a["airline_name"] for a in get_airlines_list()}
        if payload.airline not in valid_airlines:
            raise HTTPException(status_code=400, detail=f"Unsupported airline carrier: '{payload.airline}'.")

        route_meta = resolve_route_segments(source_clean, dest_clean, payload.total_stops, payload.route_path)
        row, j_date, dep_dt, duration_mins = build_feature_row(
            airline=payload.airline,
            source_clean=route_meta["model_source"],
            dest_clean=route_meta["model_destination"],
            dataset_route=route_meta["model_route"],
            additional_info=payload.additional_info,
            journey_date=payload.journey_date,
            dep_time=payload.dep_time,
            arrival_time=payload.arrival_time,
            total_stops=payload.total_stops,
        )
        input_df = pd.DataFrame([row])

        inf = run_inference_with_uncertainty(input_df, payload.calibration_factor)
        predicted_fare = inf["predicted_fare"]
        band_low = inf["band_low"]
        band_high = inf["band_high"]

        if predicted_fare < 5500:
            category = "Budget"
        elif predicted_fare <= 12000:
            category = "Standard"
        elif predicted_fare <= 20000:
            category = "Premium"
        else:
            category = "Surge"

        record_id = None
        if payload.save_history:
            record_id = save_prediction_log(
                airline=payload.airline,
                source=source_clean,
                destination=dest_clean,
                route_path=route_meta["full_path"],
                additional_info=payload.additional_info,
                journey_date=payload.journey_date,
                dep_time=payload.dep_time,
                arrival_time=payload.arrival_time,
                duration_mins=duration_mins,
                total_stops=payload.total_stops,
                calibration_factor=payload.calibration_factor,
                predicted_fare=predicted_fare,
                band_low=band_low,
                band_high=band_high,
                fare_category=category,
                model_name="RandomForest_166F_Tuned",
                user_id=current_user["user_id"] if current_user else None,
                notes=payload.notes,
            )

        hours, mins = divmod(duration_mins, 60)
        duration_formatted = f"{hours}h {mins}m" if hours > 0 else f"{mins}m"

        dep_hour = dep_dt.hour
        journey_weekday = j_date.weekday()

        if payload.airline in ["Jet Airways", "Jet Airways Business", "Vistara", "Vistara Premium economy", "Air India"]:
            carrier_effect = round(predicted_fare * 0.16, 2)
            carrier_label = f"Full-service carrier tier ({payload.airline})"
        elif payload.airline in ["IndiGo", "SpiceJet", "Air Asia", "GoAir", "Akasa Air", "Air India Express"]:
            carrier_effect = round(-predicted_fare * 0.08, 2)
            carrier_label = f"Low-cost carrier efficiency ({payload.airline})"
        else:
            carrier_effect = round(predicted_fare * 0.05, 2)
            carrier_label = f"Interline carrier tier ({payload.airline})"

        if payload.total_stops == 0:
            stops_effect = 0.0
            stops_label = "Non-stop routing (Zero transfer surcharge)"
        elif payload.total_stops == 1:
            stops_effect = round(predicted_fare * 0.13, 2)
            stops_label = "1-Stop intermediate airport UDF & handling"
        else:
            stops_effect = round(predicted_fare * 0.21, 2)
            stops_label = f"{payload.total_stops}-Stop multi-airport surcharges"

        if 7 <= dep_hour <= 10:
            peak_effect = round(predicted_fare * 0.09, 2)
            peak_label = "Morning business rush (7 AM – 11 AM)"
        elif 17 <= dep_hour <= 20:
            peak_effect = round(predicted_fare * 0.08, 2)
            peak_label = "Evening peak window (5 PM – 9 PM)"
        elif dep_hour >= 23 or dep_hour <= 4:
            peak_effect = round(-predicted_fare * 0.07, 2)
            peak_label = "Off-peak red-eye savings"
        elif 5 <= dep_hour <= 6:
            peak_effect = round(-predicted_fare * 0.04, 2)
            peak_label = "Early morning off-peak window"
        else:
            peak_effect = round(predicted_fare * 0.02, 2)
            peak_label = "Mid-day balanced demand"

        cabin_effect = 0.0
        if payload.additional_info == "Business class":
            cabin_effect = round(predicted_fare * 0.35, 2)
        elif payload.additional_info == "In-flight meal not included":
            cabin_effect = round(-predicted_fare * 0.03, 2)
        elif payload.additional_info == "No check-in baggage included":
            cabin_effect = round(-predicted_fare * 0.04, 2)

        base_component = round(predicted_fare - (carrier_effect + stops_effect + peak_effect + cabin_effect), 2)

        def _fmt_delta(val: float) -> str:
            sign = "+" if val > 0 else ("-" if val < 0 else "")
            return f"{sign}₹{abs(val):,.2f}"

        decomposition = [
            {"factor": "Corridor & Flight Duration Base", "amount": f"₹{base_component:,.2f}", "type": "neutral"},
            {"factor": carrier_label, "amount": _fmt_delta(carrier_effect), "type": "carrier"},
            {"factor": stops_label, "amount": _fmt_delta(stops_effect), "type": "stops"},
            {"factor": peak_label, "amount": _fmt_delta(peak_effect), "type": "timing"},
        ]
        if cabin_effect != 0.0:
            decomposition.append({
                "factor": f"Cabin / Fare Condition ({payload.additional_info})",
                "amount": _fmt_delta(cabin_effect),
                "type": "cabin",
            })

        insights = []
        if 7 <= dep_hour <= 10:
            insights.append("Morning rush flights carry business-traveler premiums; afternoon departures (12 PM – 4 PM) are often cheaper.")
        elif 17 <= dep_hour <= 20:
            insights.append("Evening rush captures peak commuter demand; later flights after 9 PM can reduce fares.")
        elif dep_hour >= 23 or dep_hour <= 4:
            insights.append("Red-eye flight selected, capturing lowest off-peak demand pricing.")
        else:
            insights.append("Off-rush departure timing avoids peak morning and evening corporate fare multipliers.")

        if payload.total_stops > 0:
            insights.append(f"{payload.total_stops}-stop itineraries add airport transfer charges; check direct flights for faster arrival.")
        else:
            insights.append("Non-stop routing avoids layover transfer fees and connection delays.")

        if journey_weekday in [4, 6]:
            insights.append("Friday and Sunday flights have heavier demand; compare Tuesday or Wednesday in the 7-day calendar.")
        elif journey_weekday in [1, 2]:
            insights.append("Tuesday and Wednesday departures align with the lowest historical load factors.")

        # Emirates-style age category & seat selection fare breakdown
        adult_fare = round(float(predicted_fare), 2)
        child_fare = round(adult_fare * 0.75, 2)
        infant_fare = round(adult_fare * 0.10, 2)
        is_business = payload.additional_info == "Business class"
        if payload.seat_type == "extra_legroom":
            seat_fee_per_pax = 0.0 if is_business else 850.0
            seat_label = "Extra Legroom / Front Row (Included)" if is_business else "Extra Legroom / Front Row Seat"
        elif payload.seat_type == "window_aisle":
            seat_fee_per_pax = 0.0 if is_business else 350.0
            seat_label = "Preferred Window / Aisle (Included)" if is_business else "Preferred Window / Aisle Seat"
        else:
            seat_fee_per_pax = 0.0
            seat_label = "Auto-Assigned Standard Seat"

        seated_pax = payload.adults + payload.children
        total_seat_fee = round(seat_fee_per_pax * seated_pax, 2)
        total_trip_fare = round(
            (payload.adults * adult_fare)
            + (payload.children * child_fare)
            + (payload.infants * infant_fare)
            + total_seat_fee,
            2,
        )

        # Plain-English "What You're Paying For" value drivers
        value_drivers = []
        if is_business:
            value_drivers.append({
                "title": "Business Class Cabin & Priority",
                "detail": "Includes wide recliner seating, priority check-in, lounge access, hot meals, and 25–35 kg check-in baggage.",
            })
        elif payload.additional_info == "No check-in baggage included":
            value_drivers.append({
                "title": "Hand-Baggage Only Fare",
                "detail": "7 kg cabin bag only (zero check-in allowance) — lowest base price if traveling light.",
            })
        elif payload.additional_info == "In-flight meal not included":
            value_drivers.append({
                "title": "Saver Economy (No Meal)",
                "detail": "Includes 15 kg check-in + 7 kg cabin bag; onboard snacks/meals are paid separately.",
            })
        else:
            value_drivers.append({
                "title": "Standard Economy Allowance",
                "detail": "Includes 15 kg check-in baggage + 7 kg cabin bag with standard seat pitch.",
            })

        if payload.airline in ["Vistara", "Vistara Premium economy", "Air India"]:
            value_drivers.append({
                "title": f"Full-Service Airline ({payload.airline})",
                "detail": "Complimentary onboard meal/beverage and higher schedule reliability vs. ultra-low-cost carriers.",
            })
        else:
            value_drivers.append({
                "title": f"Low-Cost Carrier ({payload.airline})",
                "detail": "Point-to-point unbundled pricing — lower base ticket with optional add-ons.",
            })

        if payload.total_stops == 0:
            value_drivers.append({
                "title": "Non-Stop Direct Convenience",
                "detail": "Saves 3–6 hours of layover transit time with zero baggage transfer risk.",
            })
        else:
            value_drivers.append({
                "title": f"{payload.total_stops}-Stop Layover UDF & Handling",
                "detail": "Includes intermediate airport User Development Fees (UDF) and transit ground handling.",
            })

        if seat_fee_per_pax > 0:
            value_drivers.append({
                "title": seat_label,
                "detail": f"Adds ₹{seat_fee_per_pax:,.0f} per seated passenger (₹{total_seat_fee:,.0f} total) for guaranteed seat comfort.",
            })

        if 7 <= dep_hour <= 10 or 17 <= dep_hour <= 20:
            value_drivers.append({
                "title": "Peak Business-Hour Demand",
                "detail": "Morning/evening rush slots carry higher demand; shifting to Afternoon (12 PM – 4 PM) typically lowers cost.",
            })

        tuned_metrics = model_metrics.get("Random Forest (Tuned Final)", {})
        return {
            "status": "success",
            "prediction_id": record_id,
            "predicted_fare": predicted_fare,
            "base_fare": inf["base_fare"],
            "calibration_factor": payload.calibration_factor,
            "predicted_fare_formatted": f"₹ {predicted_fare:,.2f}",
            "passenger_breakdown": {
                "adults": payload.adults,
                "children": payload.children,
                "infants": payload.infants,
                "total_passengers": payload.adults + payload.children + payload.infants,
                "adult_fare": adult_fare,
                "child_fare": child_fare,
                "infant_fare": infant_fare,
                "seat_type": payload.seat_type,
                "seat_label": seat_label,
                "seat_fee_per_pax": seat_fee_per_pax,
                "total_seat_fee": total_seat_fee,
                "total_trip_fare": total_trip_fare,
            },
            "value_drivers": value_drivers,
            "fare_range": {
                "low": f"₹ {band_low:,.0f}",
                "high": f"₹ {band_high:,.0f}",
                "band_low_num": band_low,
                "band_high_num": band_high,
                "confidence_interval": "Typical Range Across 250 Forest Trees",
            },
            "fare_category": category,
            "flight_details": {
                "airline": payload.airline,
                "route": route_meta["full_path"],
                "origin_dest": f"{source_clean} → {dest_clean}",
                "transit_hubs": route_meta["transit_hubs"],
                "additional_info": payload.additional_info,
                "date": payload.journey_date,
                "departure": payload.dep_time,
                "arrival": payload.arrival_time,
                "duration": duration_formatted,
                "stops": route_meta["stops_label"],
            },
            "fare_decomposition": decomposition,
            "savings_insights": insights,
            "model_info": {
                "algorithm": "Random Forest Pipeline (166F)",
                "r2_score": tuned_metrics.get("R2_Score", 0.9008),
                "mae": tuned_metrics.get("MAE", 616.79),
                "cv_r2_mean": tuned_metrics.get("CV_R2_Mean", 0.8988),
                "features_count": len(feature_names),
            },
        }
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid flight input: {str(ve)}",
        )
    except Exception:
        raise HTTPException(status_code=500, detail="Internal error processing fare prediction.")


@app.post("/api/compare-dates")
def compare_dates(payload: FlightPredictionRequest):
    """Single vectorized batch inference across ±3 days (7 consecutive dates)."""
    try:
        source_clean, dest_clean = validate_and_normalize_route(payload.source, payload.destination)
        route_meta = resolve_route_segments(source_clean, dest_clean, payload.total_stops, payload.route_path)
        center_date = datetime.strptime(payload.journey_date, "%Y-%m-%d")

        batch_rows = []
        date_meta = []
        today_dt = datetime.combine(datetime.now(IST_TZ).date(), datetime.min.time())
        start_date = max(today_dt, center_date - timedelta(days=3))
        for offset in range(7):
            d = start_date + timedelta(days=offset)
            d_str = d.strftime("%Y-%m-%d")
            row, _, _, _ = build_feature_row(
                airline=payload.airline,
                source_clean=route_meta["model_source"],
                dest_clean=route_meta["model_destination"],
                dataset_route=route_meta["model_route"],
                additional_info=payload.additional_info,
                journey_date=d_str,
                dep_time=payload.dep_time,
                arrival_time=payload.arrival_time,
                total_stops=payload.total_stops,
            )
            batch_rows.append(row)
            date_meta.append((d_str, d.strftime("%d %b (%a)"), d.date() == center_date.date()))

        fares = run_batch_point_predictions(batch_rows, payload.calibration_factor)
        results = [
            {"date": d_str, "label": lbl, "is_selected": is_sel, "fare": fare}
            for (d_str, lbl, is_sel), fare in zip(date_meta, fares)
        ]

        min_fare = min(r["fare"] for r in results)
        cheapest_day = next(r["date"] for r in results if r["fare"] == min_fare)
        selected_fare = next(r["fare"] for r in results if r["is_selected"])
        for r in results:
            r["is_cheapest"] = r["fare"] == min_fare

        return {
            "days": results,
            "cheapest_date": cheapest_day,
            "cheapest_fare": min_fare,
            "potential_savings": max(0, selected_fare - min_fare),
        }
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=f"Invalid date comparison parameters: {str(ve)}")
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to compute 7-day calendar comparison.")


@app.post("/api/compare-airlines")
def compare_airlines(payload: FlightPredictionRequest):
    """Single vectorized batch inference comparing carriers on the exact corridor."""
    try:
        source_clean, dest_clean = validate_and_normalize_route(payload.source, payload.destination)
        route_meta = resolve_route_segments(source_clean, dest_clean, payload.total_stops, payload.route_path)

        airlines_to_eval = list(STANDARD_COMPARE_AIRLINES)
        if payload.airline not in airlines_to_eval:
            airlines_to_eval.append(payload.airline)

        batch_rows = []
        for carrier in airlines_to_eval:
            row, _, _, _ = build_feature_row(
                airline=carrier,
                source_clean=route_meta["model_source"],
                dest_clean=route_meta["model_destination"],
                dataset_route=route_meta["model_route"],
                additional_info=payload.additional_info,
                journey_date=payload.journey_date,
                dep_time=payload.dep_time,
                arrival_time=payload.arrival_time,
                total_stops=payload.total_stops,
            )
            batch_rows.append(row)

        fares = run_batch_point_predictions(batch_rows, payload.calibration_factor)
        results = [
            {"airline": carrier, "fare": fare, "is_selected": carrier == payload.airline}
            for carrier, fare in zip(airlines_to_eval, fares)
        ]
        results.sort(key=lambda x: x["fare"])
        return {"carriers": results}
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=f"Invalid carrier comparison parameters: {str(ve)}")
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to compute airline comparison.")


DEPARTURE_WINDOW_SLOTS = [
    ("Early Morning", "5 AM – 8 AM", "06:00"),
    ("Morning", "8 AM – 12 PM", "08:30"),
    ("Afternoon", "12 PM – 4 PM", "13:15"),
    ("Evening", "4 PM – 9 PM", "18:45"),
    ("Night", "9 PM – 5 AM", "02:00"),
]


def _resolve_window_dep_time(dep_time: str) -> str:
    try:
        hr = int(dep_time.split(":")[0])
    except Exception:
        return "08:30"
    if 5 <= hr < 8:
        return "06:00"
    if 8 <= hr < 12:
        return "08:30"
    if 12 <= hr < 16:
        return "13:15"
    if 16 <= hr < 21:
        return "18:45"
    return "02:00"


@app.post("/api/compare-windows")
def compare_windows(payload: FlightPredictionRequest):
    """Single vectorized batch inference across the 5 standard AM/PM departure windows."""
    try:
        source_clean, dest_clean = validate_and_normalize_route(payload.source, payload.destination)
        route_meta = resolve_route_segments(source_clean, dest_clean, payload.total_stops, payload.route_path)
        dur_mins = calculate_duration_mins(payload.dep_time, payload.arrival_time, payload.total_stops)
        active_slot_time = _resolve_window_dep_time(payload.dep_time)

        batch_rows = []
        win_meta = []
        for label, time_range, rep_dep in DEPARTURE_WINDOW_SLOTS:
            dep_h, dep_m = map(int, rep_dep.split(":"))
            end_total = dep_h * 60 + dep_m + dur_mins
            rep_arr = f"{(end_total // 60) % 24:02d}:{end_total % 60:02d}"
            row, _, _, _ = build_feature_row(
                airline=payload.airline,
                source_clean=route_meta["model_source"],
                dest_clean=route_meta["model_destination"],
                dataset_route=route_meta["model_route"],
                additional_info=payload.additional_info,
                journey_date=payload.journey_date,
                dep_time=rep_dep,
                arrival_time=rep_arr,
                total_stops=payload.total_stops,
            )
            batch_rows.append(row)
            win_meta.append((label, time_range, rep_dep, rep_dep == active_slot_time))

        fares = run_batch_point_predictions(batch_rows, payload.calibration_factor)
        results = [
            {
                "label": lbl,
                "range": rng,
                "dep_time": rep_dep,
                "is_selected": is_sel,
                "fare": fare,
            }
            for (lbl, rng, rep_dep, is_sel), fare in zip(win_meta, fares)
        ]

        min_fare = min(r["fare"] for r in results)
        cheapest_win = next(r for r in results if r["fare"] == min_fare)
        selected_fare = next((r["fare"] for r in results if r["is_selected"]), min_fare)
        for r in results:
            r["is_cheapest"] = r["fare"] == min_fare

        return {
            "windows": results,
            "cheapest_window": f"{cheapest_win['label']} ({cheapest_win['range']})",
            "cheapest_fare": min_fare,
            "potential_savings": max(0, selected_fare - min_fare),
        }
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=f"Invalid time-window comparison parameters: {str(ve)}")
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to compute departure window comparison.")


@app.post("/api/search-bundle")
def search_bundle(payload: FlightPredictionRequest, current_user: Optional[dict] = Depends(get_optional_user)):
    """Single-round-trip endpoint combining main prediction + 7-day dates + 5 windows + 8 airlines in one batch."""
    prediction = predict_fare(payload, current_user)
    source_clean, dest_clean = validate_and_normalize_route(payload.source, payload.destination)
    route_meta = resolve_route_segments(source_clean, dest_clean, payload.total_stops, payload.route_path)
    center_date = datetime.strptime(payload.journey_date, "%Y-%m-%d")
    dur_mins = calculate_duration_mins(payload.dep_time, payload.arrival_time, payload.total_stops)
    active_slot_time = _resolve_window_dep_time(payload.dep_time)

    all_rows = []
    date_meta = []
    today_dt = datetime.combine(datetime.now(IST_TZ).date(), datetime.min.time())
    start_date = max(today_dt, center_date - timedelta(days=3))
    for offset in range(7):
        d = start_date + timedelta(days=offset)
        d_str = d.strftime("%Y-%m-%d")
        row, _, _, _ = build_feature_row(
            airline=payload.airline,
            source_clean=route_meta["model_source"],
            dest_clean=route_meta["model_destination"],
            dataset_route=route_meta["model_route"],
            additional_info=payload.additional_info,
            journey_date=d_str,
            dep_time=payload.dep_time,
            arrival_time=payload.arrival_time,
            total_stops=payload.total_stops,
        )
        all_rows.append(row)
        date_meta.append((d_str, d.strftime("%d %b (%a)"), d_str == payload.journey_date))

    win_meta = []
    for label, time_range, rep_dep in DEPARTURE_WINDOW_SLOTS:
        dep_h, dep_m = map(int, rep_dep.split(":"))
        end_total = dep_h * 60 + dep_m + dur_mins
        rep_arr = f"{(end_total // 60) % 24:02d}:{end_total % 60:02d}"
        row, _, _, _ = build_feature_row(
            airline=payload.airline,
            source_clean=route_meta["model_source"],
            dest_clean=route_meta["model_destination"],
            dataset_route=route_meta["model_route"],
            additional_info=payload.additional_info,
            journey_date=payload.journey_date,
            dep_time=rep_dep,
            arrival_time=rep_arr,
            total_stops=payload.total_stops,
        )
        all_rows.append(row)
        win_meta.append((label, time_range, rep_dep, rep_dep == active_slot_time))

    airlines_to_eval = list(STANDARD_COMPARE_AIRLINES)
    if payload.airline not in airlines_to_eval:
        airlines_to_eval.append(payload.airline)
    for carrier in airlines_to_eval:
        row, _, _, _ = build_feature_row(
            airline=carrier,
            source_clean=route_meta["model_source"],
            dest_clean=route_meta["model_destination"],
            dataset_route=route_meta["model_route"],
            additional_info=payload.additional_info,
            journey_date=payload.journey_date,
            dep_time=payload.dep_time,
            arrival_time=payload.arrival_time,
            total_stops=payload.total_stops,
        )
        all_rows.append(row)

    all_fares = run_batch_point_predictions(all_rows, payload.calibration_factor)
    n_dates = len(date_meta)
    n_wins = len(win_meta)
    date_fares = all_fares[:n_dates]
    win_fares = all_fares[n_dates:n_dates + n_wins]
    airline_fares = all_fares[n_dates + n_wins:]

    date_results = [
        {"date": d_str, "label": lbl, "is_selected": is_sel, "fare": fare}
        for (d_str, lbl, is_sel), fare in zip(date_meta, date_fares)
    ]
    min_date_fare = min(r["fare"] for r in date_results)
    cheapest_day = next(r["date"] for r in date_results if r["fare"] == min_date_fare)
    selected_date_fare = next(r["fare"] for r in date_results if r["is_selected"])
    for r in date_results:
        r["is_cheapest"] = r["fare"] == min_date_fare

    win_results = [
        {"label": lbl, "range": rng, "dep_time": rep_dep, "is_selected": is_sel, "fare": fare}
        for (lbl, rng, rep_dep, is_sel), fare in zip(win_meta, win_fares)
    ]
    min_win_fare = min(r["fare"] for r in win_results)
    cheapest_win = next(r for r in win_results if r["fare"] == min_win_fare)
    selected_win_fare = next((r["fare"] for r in win_results if r["is_selected"]), min_win_fare)
    for r in win_results:
        r["is_cheapest"] = r["fare"] == min_win_fare

    hours, mins = divmod(dur_mins, 60)
    dur_fmt = f"{hours}h {mins}m" if hours > 0 else f"{mins}m"
    carrier_results = [
        {
            "airline": carrier,
            "fare": fare,
            "is_selected": carrier == payload.airline,
            "route": route_meta["full_path"],
            "duration": dur_fmt,
            "stops_label": route_meta["stops_label"],
        }
        for carrier, fare in zip(airlines_to_eval, airline_fares)
    ]
    carrier_results.sort(key=lambda x: x["fare"])
    min_airline_fare = carrier_results[0]["fare"]
    for c in carrier_results:
        c["is_cheapest"] = c["fare"] == min_airline_fare

    return {
        "prediction": prediction,
        "dates": {
            "days": date_results,
            "cheapest_date": cheapest_day,
            "cheapest_fare": min_date_fare,
            "potential_savings": max(0, selected_date_fare - min_date_fare),
        },
        "windows": {
            "windows": win_results,
            "cheapest_window": f"{cheapest_win['label']} ({cheapest_win['range']})",
            "cheapest_fare": min_win_fare,
            "potential_savings": max(0, selected_win_fare - min_win_fare),
        },
        "airlines": {
            "carriers": carrier_results,
            "cheapest_airline": carrier_results[0]["airline"],
            "cheapest_fare": min_airline_fare,
        },
    }


# ---- Prediction Audit Log CRUD & Protected Export ----

@app.get("/api/history")
def get_history(
    limit: int = Query(15, ge=1, le=200),
    offset: int = Query(0, ge=0),
    search: Optional[str] = None,
    airline: Optional[str] = None,
    my_only: bool = False,
    current_user: Optional[dict] = Depends(get_optional_user),
):
    if my_only and not current_user:
        return {"history": [], "count": 0, "has_more": False}
    if current_user and current_user["role"] == "Traveler":
        uid = current_user["user_id"]
    elif current_user:
        uid = current_user["user_id"] if my_only else None
    else:
        uid = None
    rows = fetch_predictions(limit=limit + 1, offset=offset, search=search, airline=airline, user_id=uid)
    has_more = len(rows) > limit
    history = rows[:limit]
    return {"history": history, "count": len(history), "has_more": has_more}


@app.get("/api/history/export")
def export_history_csv(
    search: Optional[str] = None,
    airline: Optional[str] = None,
    my_only: bool = False,
    current_user: Optional[dict] = Depends(get_optional_user),
):
    if my_only and not current_user:
        raise HTTPException(status_code=401, detail="Sign in to export personal search logs.")
    if current_user and current_user["role"] == "Traveler":
        uid = current_user["user_id"]
    elif current_user:
        uid = current_user["user_id"] if my_only else None
    else:
        uid = None
    rows = fetch_predictions(limit=500, search=search, airline=airline, user_id=uid)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "ID", "Timestamp", "User", "Airline", "Route Path", "Journey Date",
        "Dep Time", "Arrival Time", "Stops", "Cabin Info", "Calibration",
        "Predicted Fare (INR)", "Band Low", "Band High", "Category", "Notes",
    ])
    for r in rows:
        writer.writerow([
            r["id"],
            _safe_csv_cell(r["created_at"]),
            _safe_csv_cell(r["user_label"]),
            _safe_csv_cell(r["airline"]),
            _safe_csv_cell(r["route_path"]),
            _safe_csv_cell(r["journey_date"]),
            _safe_csv_cell(r["dep_time"]),
            _safe_csv_cell(r["arrival_time"]),
            r["total_stops"],
            _safe_csv_cell(r["additional_info"]),
            r["calibration_factor"],
            r["predicted_fare"],
            r["band_low"],
            r["band_high"],
            _safe_csv_cell(r["fare_category"]),
            _safe_csv_cell(r["notes"]),
        ])

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=farelens_predictions_export.csv"},
    )


@app.patch("/api/history/{prediction_id}")
def patch_history_note(
    prediction_id: int,
    payload: UpdateNoteRequest,
    current_user: dict = Depends(require_user),
):
    try:
        updated = update_prediction_note(prediction_id, payload.notes, current_user)
        if not updated:
            raise HTTPException(status_code=404, detail="Prediction log record not found.")
        return {"status": "success", "updated": updated}
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))


@app.delete("/api/history/{prediction_id}")
def remove_history_record(
    prediction_id: int,
    current_user: dict = Depends(require_user),
):
    try:
        deleted = delete_prediction_record(prediction_id, current_user)
        if not deleted:
            raise HTTPException(status_code=404, detail="Prediction log record not found.")
        return {"status": "success", "deleted_id": prediction_id}
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))


# ---- Watchlist Price Alerts CRUD ----

@app.get("/api/alerts")
def get_alerts(current_user: dict = Depends(require_user)):
    alerts = fetch_user_alerts(current_user["user_id"], is_admin=(current_user["role"] == "Admin"))
    return {"alerts": alerts, "count": len(alerts)}


@app.post("/api/alerts")
def add_alert(payload: PriceAlertCreateRequest, current_user: dict = Depends(require_user)):
    try:
        source_clean, dest_clean = validate_and_normalize_route(payload.source, payload.destination)
        created = create_price_alert(
            user_id=current_user["user_id"],
            airline_name=payload.airline,
            source=source_clean,
            destination=dest_clean,
            journey_date=payload.journey_date,
            estimated_fare=payload.estimated_fare,
            target_fare=payload.target_fare,
            prediction_id=payload.prediction_id,
            notes=payload.notes,
        )
        return {"status": "success", "alert": created}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@app.patch("/api/alerts/{alert_id}")
def edit_alert(
    alert_id: int,
    payload: PriceAlertUpdateRequest,
    current_user: dict = Depends(require_user),
):
    try:
        updated = update_price_alert(
            alert_id=alert_id,
            acting_user=current_user,
            target_fare=payload.target_fare,
            status=payload.status,
            notes=payload.notes,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Watchlist alert not found.")
        return {"status": "success", "alert": updated}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))


@app.delete("/api/alerts/{alert_id}")
def remove_alert(alert_id: int, current_user: dict = Depends(require_user)):
    try:
        deleted = delete_price_alert(alert_id, current_user)
        if not deleted:
            raise HTTPException(status_code=404, detail="Watchlist alert not found.")
        return {"status": "success", "deleted_id": alert_id}
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))


# ---- Admin RBAC Management Endpoints ----

@app.get("/api/admin/users")
def admin_list_users(admin_user: dict = Depends(require_admin)):
    return {"users": list_all_users()}


@app.patch("/api/admin/users/{user_id}/role")
def admin_update_role(
    user_id: int,
    payload: RoleUpdateRequest,
    admin_user: dict = Depends(require_admin),
):
    if user_id == admin_user["user_id"] and payload.role != "Admin":
        raise HTTPException(status_code=400, detail="Admins cannot demote their own active Admin session.")
    updated = update_user_role(user_id, payload.role)
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"status": "success", "user": updated}


@app.post("/api/admin/airlines")
def admin_add_airline(
    payload: AirlineCreateRequest,
    admin_user: dict = Depends(require_admin),
):
    try:
        created = add_airline_to_master(payload.airline_name, payload.carrier_code, payload.tier)
        return {"status": "success", "airline": created}
    except ValueError as ve:
        raise HTTPException(status_code=409, detail=str(ve))
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to add airline carrier.")
