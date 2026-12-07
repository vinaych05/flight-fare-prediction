"""
Database Management Module — MySQL 8.0 / TiDB Cloud Serverless (3NF Relational Schema)
Target Database: flight_fare_db (6 Normalized 3NF Tables with Foreign Keys & Indexes)
Driver: PyMySQL
"""

import os
import json
import hashlib
import queue
from contextlib import contextmanager
from types import SimpleNamespace
from datetime import datetime
from typing import Optional, List, Dict, Any
import pymysql
from pymysql.cursors import DictCursor
from pymysql.err import IntegrityError
from backend.security import load_local_env

try:
    import certifi
except ImportError:
    certifi = None

load_local_env()

MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1").strip()
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306").strip() or "3306")
MYSQL_USER = os.getenv("MYSQL_USER", "root").strip()
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DB = os.getenv("MYSQL_DB", "flight_fare_db").strip()
MYSQL_SSL = os.getenv("MYSQL_SSL", "").strip().lower() in ("1", "true", "yes") or "tidbcloud.com" in MYSQL_HOST.lower()

active_db_type = "MySQL 8.0 (Cloud Relational DB)"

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


def _connect_kwargs(include_db: bool = True) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {
        "host": MYSQL_HOST,
        "port": MYSQL_PORT,
        "user": MYSQL_USER,
        "password": MYSQL_PASSWORD,
        "charset": "utf8mb4",
        "cursorclass": DictCursor,
        "autocommit": True,
        "connect_timeout": 10,
        "read_timeout": 15,
        "write_timeout": 15,
    }
    if include_db:
        kwargs["database"] = MYSQL_DB
    if MYSQL_SSL:
        kwargs["ssl"] = {"ca": certifi.where()} if certifi is not None else {"ssl_mode": "REQUIRED"}
    return kwargs


_CONN_POOL: "queue.LifoQueue[pymysql.connections.Connection]" = queue.LifoQueue(maxsize=6)


@contextmanager
def get_connection(include_db: bool = True):
    if not include_db:
        conn = pymysql.connect(**_connect_kwargs(include_db=False))
        try:
            yield conn
        finally:
            conn.close()
        return

    conn = None
    try:
        conn = _CONN_POOL.get_nowait()
        conn.ping(reconnect=False)
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        conn = pymysql.connect(**_connect_kwargs(include_db=True))

    broken = False
    try:
        yield conn
    except Exception:
        broken = True
        raise
    finally:
        if broken:
            try:
                conn.close()
            except Exception:
                pass
        else:
            try:
                _CONN_POOL.put_nowait(conn)
            except queue.Full:
                try:
                    conn.close()
                except Exception:
                    pass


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


def _create_tables_if_needed():
    """Creates the 6 normalized 3NF MySQL tables with PRIMARY KEY, FOREIGN KEY, and INDEX constraints."""
    with get_connection(include_db=False) as root_conn:
        with root_conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{MYSQL_DB}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")

    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS users (
            id INT AUTO_INCREMENT PRIMARY KEY,
            full_name VARCHAR(120) NOT NULL,
            email VARCHAR(190) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            role ENUM('Traveler', 'Analyst', 'Admin') NOT NULL DEFAULT 'Traveler',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS airports_master (
            airport_code VARCHAR(8) PRIMARY KEY,
            city_name VARCHAR(100) NOT NULL,
            state_name VARCHAR(100) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS airlines_master (
            airline_id INT AUTO_INCREMENT PRIMARY KEY,
            airline_name VARCHAR(120) NOT NULL UNIQUE,
            carrier_code VARCHAR(16) NOT NULL UNIQUE,
            airline_tier VARCHAR(80) NOT NULL DEFAULT 'Standard',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS flight_predictions (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_id INT NULL,
            airline_id INT NOT NULL,
            source_code VARCHAR(8) NOT NULL,
            dest_code VARCHAR(8) NOT NULL,
            route_str VARCHAR(120) NOT NULL,
            additional_info VARCHAR(100) NOT NULL DEFAULT 'No info',
            journey_date VARCHAR(20) NOT NULL,
            dep_time VARCHAR(16) NOT NULL,
            arrival_time VARCHAR(16) NOT NULL,
            duration_mins INT NOT NULL,
            total_stops INT NOT NULL,
            calibration_factor DECIMAL(6,3) NOT NULL DEFAULT 1.000,
            predicted_fare DECIMAL(10,2) NOT NULL,
            fare_lower DECIMAL(10,2) NOT NULL,
            fare_upper DECIMAL(10,2) NOT NULL,
            fare_category VARCHAR(60) NOT NULL DEFAULT 'Standard',
            model_name VARCHAR(80) NOT NULL DEFAULT 'RandomForest_166F_Tuned',
            notes VARCHAR(500) NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_pred_user_id (user_id, id),
            INDEX idx_pred_user_created (user_id, created_at),
            INDEX idx_pred_airline_id (airline_id),
            CONSTRAINT fk_pred_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL,
            CONSTRAINT fk_pred_airline FOREIGN KEY (airline_id) REFERENCES airlines_master(airline_id),
            CONSTRAINT fk_pred_source FOREIGN KEY (source_code) REFERENCES airports_master(airport_code),
            CONSTRAINT fk_pred_dest FOREIGN KEY (dest_code) REFERENCES airports_master(airport_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS fare_alerts (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_id INT NOT NULL,
            prediction_id INT NULL,
            airline_id INT NOT NULL,
            source_code VARCHAR(8) NOT NULL,
            dest_code VARCHAR(8) NOT NULL,
            journey_date VARCHAR(20) NOT NULL,
            estimated_fare DECIMAL(10,2) NOT NULL,
            target_fare DECIMAL(10,2) NOT NULL,
            status ENUM('Active', 'Target Met', 'Paused') NOT NULL DEFAULT 'Active',
            notes VARCHAR(500) NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_alert_user_id (user_id, id),
            INDEX idx_alert_user_status (user_id, status),
            CONSTRAINT fk_alert_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            CONSTRAINT fk_alert_pred FOREIGN KEY (prediction_id) REFERENCES flight_predictions(id) ON DELETE SET NULL,
            CONSTRAINT fk_alert_airline FOREIGN KEY (airline_id) REFERENCES airlines_master(airline_id),
            CONSTRAINT fk_alert_source FOREIGN KEY (source_code) REFERENCES airports_master(airport_code),
            CONSTRAINT fk_alert_dest FOREIGN KEY (dest_code) REFERENCES airports_master(airport_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS model_benchmarks (
            model_name VARCHAR(100) PRIMARY KEY,
            r2_score DOUBLE NOT NULL,
            mae DOUBLE NOT NULL,
            rmse DOUBLE NOT NULL,
            cv_r2_mean DOUBLE NULL,
            cv_r2_std DOUBLE NULL,
            feature_count INT NOT NULL DEFAULT 166,
            is_selected BOOLEAN NOT NULL DEFAULT FALSE,
            evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
    ]
    with get_connection() as conn:
        with conn.cursor() as cur:
            for ddl in ddl_statements:
                cur.execute(ddl)
            for idx_sql in [
                "CREATE INDEX idx_pred_user_created ON flight_predictions (user_id, created_at)",
                "CREATE INDEX idx_pred_airline_id ON flight_predictions (airline_id)",
                "CREATE INDEX idx_alert_user_status ON fare_alerts (user_id, status)",
            ]:
                try:
                    cur.execute(idx_sql)
                except Exception:
                    pass


_SCHEMA_INITIALIZED = False


def seed_master_data(force: bool = False):
    """Idempotently creates 3NF MySQL tables and seeds airports, airlines, and demo stakeholder accounts."""
    global _SCHEMA_INITIALIZED
    if not _SCHEMA_INITIALIZED or force:
        _create_tables_if_needed()
        _SCHEMA_INITIALIZED = True

    with get_connection() as conn:
        with conn.cursor() as cur:
            if not force:
                cur.execute("SELECT COUNT(*) AS cnt FROM airports_master")
                ap_cnt = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) AS cnt FROM airlines_master")
                al_cnt = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) AS cnt FROM users")
                us_cnt = int(cur.fetchone()["cnt"])
                if ap_cnt >= 7 and al_cnt >= 14 and us_cnt >= 3:
                    return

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
                cur.execute(
                    """
                    INSERT IGNORE INTO airports_master (airport_code, city_name, state_name, is_active)
                    VALUES (%s, %s, %s, TRUE)
                    """,
                    (code, city, state),
                )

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
                ("Akasa Air", "QP", "Low-Cost Carrier"),
                ("Air India Express", "IX", "Low-Cost Carrier"),
            ]
            for name, code, tier in airlines:
                cur.execute(
                    """
                    INSERT IGNORE INTO airlines_master (airline_name, carrier_code, airline_tier, is_active)
                    VALUES (%s, %s, %s, TRUE)
                    """,
                    (name, code, tier),
                )

            if os.getenv("ENABLE_DEMO_ACCOUNTS", "true").lower() == "true":
                from backend.security import hash_password

                demo_users = [
                    ("Vinay Cheekati (Traveler Demo)", "traveler@aeroprice.in", "Traveler@123", "Traveler"),
                    ("Lokesh Bommineni (Analyst Demo)", "analyst@aeroprice.in", "Analyst@123", "Analyst"),
                    ("Admin Evaluator (RBAC Demo)", "admin@aeroprice.in", "Admin@123", "Admin"),
                ]
                for full_name, email, raw_pw, role in demo_users:
                    cur.execute(
                        """
                        INSERT IGNORE INTO users (full_name, email, password_hash, role, is_active)
                        VALUES (%s, %s, %s, %s, TRUE)
                        """,
                        (full_name, email, hash_password(raw_pw), role),
                    )


def sync_benchmarks_to_db(metrics_dict: Dict[str, Any], feature_count: int = 166, force: bool = False):
    """Upserts ML benchmark metrics into the MySQL model_benchmarks table."""
    if not metrics_dict:
        return
    with get_connection() as conn:
        with conn.cursor() as cur:
            if not force:
                cur.execute("SELECT COUNT(*) AS cnt FROM model_benchmarks")
                if int(cur.fetchone()["cnt"]) >= len(metrics_dict):
                    return
            for model_name, vals in metrics_dict.items():
                cur.execute(
                    """
                    INSERT INTO model_benchmarks
                        (model_name, r2_score, mae, rmse, cv_r2_mean, cv_r2_std, feature_count, is_selected)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        r2_score = VALUES(r2_score),
                        mae = VALUES(mae),
                        rmse = VALUES(rmse),
                        cv_r2_mean = VALUES(cv_r2_mean),
                        cv_r2_std = VALUES(cv_r2_std),
                        feature_count = VALUES(feature_count),
                        is_selected = VALUES(is_selected)
                    """,
                    (
                        model_name,
                        float(vals.get("R2_Score", 0.0)),
                        float(vals.get("MAE", 0.0)),
                        float(vals.get("RMSE", 0.0)),
                        vals.get("CV_R2_Mean"),
                        vals.get("CV_R2_Std"),
                        int(feature_count),
                        bool(vals.get("Selected", False)),
                    ),
                )


# ---- User & Auth CRUD ----

def _to_user_obj(row: Optional[dict]) -> Optional[SimpleNamespace]:
    if not row:
        return None
    return SimpleNamespace(
        id=int(row["id"]),
        full_name=row["full_name"],
        email=row["email"],
        password_hash=row["password_hash"],
        role=_normalize_role(row.get("role", "Traveler")),
        is_active=bool(row.get("is_active", True)),
    )


def get_user_by_email(email: str) -> Optional[SimpleNamespace]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE email = %s LIMIT 1", (email.lower().strip(),))
            return _to_user_obj(cur.fetchone())


def get_user_by_id(user_id: int) -> Optional[SimpleNamespace]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE id = %s LIMIT 1", (int(user_id),))
            return _to_user_obj(cur.fetchone())


def create_user(full_name: str, email: str, password_hash: str, role: str = "Traveler") -> Dict[str, Any]:
    norm_role = _normalize_role(role)
    clean_name = full_name.strip()
    clean_email = email.lower().strip()
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role, is_active)
                VALUES (%s, %s, %s, %s, TRUE)
                """,
                (clean_name, clean_email, password_hash, norm_role),
            )
            uid = int(cur.lastrowid)
    return {"id": uid, "full_name": clean_name, "email": clean_email, "role": norm_role}


def delete_user_by_email(email: str) -> bool:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE email = %s", (email.lower().strip(),))
            return cur.rowcount > 0


def list_all_users() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, full_name, email, role, is_active, created_at FROM users ORDER BY id ASC LIMIT 200"
            )
            rows = cur.fetchall()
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
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET role = %s WHERE id = %s", (norm_role, int(user_id)))
            cur.execute("SELECT id, full_name, email, role FROM users WHERE id = %s LIMIT 1", (int(user_id),))
            updated = cur.fetchone()
    if not updated:
        return None
    return {
        "id": int(updated["id"]),
        "full_name": updated["full_name"],
        "email": updated["email"],
        "role": _normalize_role(updated["role"]),
    }


# ---- Master Catalog CRUD ----

def get_airports_list() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT airport_code, city_name, state_name FROM airports_master WHERE is_active = TRUE ORDER BY city_name ASC"
            )
            rows = cur.fetchall()
    return [
        {"airport_code": r["airport_code"], "city_name": r["city_name"], "state_name": r.get("state_name", "")}
        for r in rows
    ]


HISTORICAL_CARRIERS = {
    "Jet Airways",
    "Jet Airways Business",
    "GoAir",
    "Trujet",
    "Multiple carriers",
    "Multiple carriers Premium economy",
    "Air Asia",
    "Vistara",
    "Vistara Premium economy",
}


def get_airlines_list() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT airline_id, airline_name, carrier_code, airline_tier FROM airlines_master WHERE is_active = TRUE ORDER BY airline_name ASC"
            )
            rows = cur.fetchall()
    return [
        {
            "id": int(r["airline_id"]),
            "airline_name": r["airline_name"],
            "carrier_code": r.get("carrier_code", ""),
            "tier": r.get("airline_tier", "Standard"),
            "is_historical": r["airline_name"] in HISTORICAL_CARRIERS or "Historical" in r.get("airline_tier", ""),
        }
        for r in rows
    ]


def add_airline_to_master(airline_name: str, carrier_code: str, tier: str = "Low-Cost Carrier") -> Dict[str, Any]:
    name_clean = airline_name.strip()
    code_clean = carrier_code.strip().upper()
    tier_clean = tier.strip() or "Standard"
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT airline_id FROM airlines_master WHERE airline_name = %s OR carrier_code = %s LIMIT 1",
                (name_clean, code_clean),
            )
            if cur.fetchone():
                raise ValueError("Airline or carrier code already exists")
            try:
                cur.execute(
                    """
                    INSERT INTO airlines_master (airline_name, carrier_code, airline_tier, is_active)
                    VALUES (%s, %s, %s, TRUE)
                    """,
                    (name_clean, code_clean, tier_clean),
                )
            except IntegrityError:
                raise ValueError("Airline or carrier code already exists")
            aid = int(cur.lastrowid)
    return {
        "id": aid,
        "airline_name": name_clean,
        "carrier_code": code_clean,
        "tier": tier_clean,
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
    src_code = CITY_TO_CODE.get(source)
    dst_code = CITY_TO_CODE.get(destination)
    if not src_code or not dst_code:
        raise ValueError("Unsupported origin or destination city.")

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT airline_id FROM airlines_master WHERE airline_name = %s AND is_active = TRUE LIMIT 1",
                (airline,),
            )
            airline_row = cur.fetchone()
            if not airline_row:
                raise ValueError(f"Unknown or inactive airline carrier: '{airline}'")
            aid = int(airline_row["airline_id"])
            clean_note = notes.strip() if notes and notes.strip() else ""

            if not clean_note:
                user_filter = "user_id = %s" if user_id is not None else "user_id IS NULL"
                user_params: tuple = (int(user_id),) if user_id is not None else ()
                cur.execute(
                    f"""
                    SELECT id, airline_id, source_code, dest_code, journey_date, dep_time, total_stops, additional_info
                    FROM flight_predictions
                    WHERE {user_filter}
                      AND created_at >= (NOW() - INTERVAL 5 MINUTE)
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    user_params,
                )
                latest = cur.fetchone()
                if latest and (
                    int(latest["airline_id"]) == aid
                    and latest["source_code"] == src_code
                    and latest["dest_code"] == dst_code
                    and latest["journey_date"] == journey_date
                    and latest["dep_time"] == dep_time
                    and int(latest["total_stops"]) == int(total_stops)
                    and latest["additional_info"] == additional_info
                ):
                    return int(latest["id"])

            cur.execute(
                """
                INSERT INTO flight_predictions (
                    user_id, airline_id, source_code, dest_code, route_str, additional_info,
                    journey_date, dep_time, arrival_time, duration_mins, total_stops,
                    calibration_factor, predicted_fare, fare_lower, fare_upper,
                    fare_category, model_name, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    int(user_id) if user_id is not None else None,
                    aid,
                    src_code,
                    dst_code,
                    route_path,
                    additional_info,
                    journey_date,
                    dep_time,
                    arrival_time,
                    int(duration_mins),
                    int(total_stops),
                    round(float(calibration_factor), 3),
                    round(float(predicted_fare), 2),
                    round(float(band_low), 2),
                    round(float(band_high), 2),
                    fare_category,
                    model_name,
                    clean_note,
                ),
            )
            return int(cur.lastrowid)


def fetch_predictions(
    limit: int = 30,
    search: Optional[str] = None,
    airline: Optional[str] = None,
    user_id: Optional[int] = None,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    where_clauses = []
    params: List[Any] = []

    if airline:
        where_clauses.append("am.airline_name = %s")
        params.append(airline)
    if user_id is not None:
        where_clauses.append("fp.user_id = %s")
        params.append(int(user_id))
    if search and search.strip():
        like = f"%{search.strip()}%"
        where_clauses.append(
            "(fp.route_str LIKE %s OR fp.notes LIKE %s OR fp.source_code LIKE %s OR fp.dest_code LIKE %s OR am.airline_name LIKE %s)"
        )
        params.extend([like, like, like, like, like])

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    sql = f"""
        SELECT
            fp.*,
            am.airline_name,
            src.city_name AS source_city,
            dst.city_name AS dest_city,
            u.full_name AS user_full_name
        FROM flight_predictions fp
        JOIN airlines_master am ON fp.airline_id = am.airline_id
        JOIN airports_master src ON fp.source_code = src.airport_code
        JOIN airports_master dst ON fp.dest_code = dst.airport_code
        LEFT JOIN users u ON fp.user_id = u.id
        {where_sql}
        ORDER BY fp.id DESC
        LIMIT %s OFFSET %s
    """
    params.extend([int(limit), max(0, int(offset))])

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()

    results = []
    for r in rows:
        uid = r.get("user_id")
        full_name = r.get("user_full_name") or "guest"
        src_code = r.get("source_code", "--")
        dst_code = r.get("dest_code", "--")
        results.append({
            "id": int(r["id"]),
            "user_id": int(uid) if uid is not None else None,
            "user_label": full_name.split("(")[0].strip() if full_name != "guest" else "guest",
            "airline": r.get("airline_name", "--"),
            "source_code": src_code,
            "dest_code": dst_code,
            "source": r.get("source_city") or src_code,
            "destination": r.get("dest_city") or dst_code,
            "route_path": r.get("route_str") or f"{src_code} → {dst_code}",
            "additional_info": r.get("additional_info", "No info"),
            "journey_date": r.get("journey_date", ""),
            "dep_time": r.get("dep_time", ""),
            "arrival_time": r.get("arrival_time", ""),
            "duration_mins": int(r.get("duration_mins", 0)),
            "total_stops": int(r.get("total_stops", 0)),
            "calibration_factor": float(r.get("calibration_factor", 1.0)),
            "predicted_fare": float(r.get("predicted_fare", 0.0)),
            "band_low": float(r.get("fare_lower", 0.0)),
            "band_high": float(r.get("fare_upper", 0.0)),
            "fare_category": r.get("fare_category", "Standard"),
            "notes": r.get("notes") or "",
            "created_at": _fmt_dt(r.get("created_at")),
        })
    return results


def update_prediction_note(prediction_id: int, notes: str, acting_user: dict) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, user_id FROM flight_predictions WHERE id = %s LIMIT 1", (int(prediction_id),))
            rec = cur.fetchone()
            if not rec:
                return None
            if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
                raise PermissionError("You can only edit notes on your own predictions.")
            clean_note = notes.strip() if notes and notes.strip() else ""
            cur.execute("UPDATE flight_predictions SET notes = %s WHERE id = %s", (clean_note, int(prediction_id)))
            return {"id": int(prediction_id), "notes": clean_note}


def delete_prediction_record(prediction_id: int, acting_user: dict) -> bool:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, user_id FROM flight_predictions WHERE id = %s LIMIT 1", (int(prediction_id),))
            rec = cur.fetchone()
            if not rec:
                return False
            if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
                raise PermissionError("You can only delete your own predictions.")
            cur.execute("DELETE FROM flight_predictions WHERE id = %s", (int(prediction_id),))
            return True


def delete_prediction_by_id_raw(prediction_id: int) -> bool:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM flight_predictions WHERE id = %s", (int(prediction_id),))
            return cur.rowcount > 0


# ---- Price Watchlist Alerts CRUD (fare_alerts) ----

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
    src_code = CITY_TO_CODE.get(source)
    dst_code = CITY_TO_CODE.get(destination)
    if not src_code or not dst_code:
        raise ValueError("Unsupported origin or destination city.")

    status = "Target Met" if estimated_fare <= target_fare else "Active"
    clean_notes = notes.strip() if notes and notes.strip() else ""
    est_val = round(float(estimated_fare), 2)
    tgt_val = round(float(target_fare), 2)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT airline_id, airline_name FROM airlines_master WHERE airline_name = %s AND is_active = TRUE LIMIT 1",
                (airline_name,),
            )
            airline_row = cur.fetchone()
            if not airline_row:
                raise ValueError(f"Unknown or inactive airline carrier: '{airline_name}'")
            aid = int(airline_row["airline_id"])

            cur.execute(
                """
                INSERT INTO fare_alerts (
                    user_id, prediction_id, airline_id, source_code, dest_code,
                    journey_date, estimated_fare, target_fare, status, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    int(user_id),
                    int(prediction_id) if prediction_id is not None else None,
                    aid,
                    src_code,
                    dst_code,
                    journey_date,
                    est_val,
                    tgt_val,
                    status,
                    clean_notes,
                ),
            )
            alert_id = int(cur.lastrowid)

    return {
        "id": alert_id,
        "route": f"{src_code} → {dst_code}",
        "airline": airline_row["airline_name"],
        "journey_date": journey_date,
        "estimated_fare": est_val,
        "target_fare": tgt_val,
        "status": status,
        "notes": clean_notes,
    }


def fetch_user_alerts(user_id: int, is_admin: bool = False) -> List[Dict[str, Any]]:
    where_sql = "" if is_admin else "WHERE fa.user_id = %s"
    params = () if is_admin else (int(user_id),)
    sql = f"""
        SELECT fa.*, am.airline_name
        FROM fare_alerts fa
        JOIN airlines_master am ON fa.airline_id = am.airline_id
        {where_sql}
        ORDER BY fa.id DESC
        LIMIT 200
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    return [
        {
            "id": int(r["id"]),
            "user_id": int(r["user_id"]),
            "route": f"{r.get('source_code', '--')} → {r.get('dest_code', '--')}",
            "airline": r.get("airline_name", "--"),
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
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM fare_alerts WHERE id = %s LIMIT 1", (int(alert_id),))
            rec = cur.fetchone()
            if not rec:
                return None
            if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
                raise PermissionError("You can only modify your own price alerts.")

            set_clauses = []
            params: List[Any] = []
            if target_fare is not None:
                new_target = round(float(target_fare), 2)
                set_clauses.append("target_fare = %s")
                params.append(new_target)
                if status != "Paused" and rec.get("status") != "Paused":
                    est = float(rec.get("estimated_fare", 0.0))
                    auto_status = "Target Met" if est <= new_target else "Active"
                    set_clauses.append("status = %s")
                    params.append(auto_status)
            if status is not None:
                if status not in ["Active", "Target Met", "Paused"]:
                    raise ValueError("Status must be Active, Target Met, or Paused.")
                set_clauses.append("status = %s")
                params.append(status)
            if notes is not None:
                set_clauses.append("notes = %s")
                params.append(notes.strip() if notes and notes.strip() else "")

            if set_clauses:
                params.append(int(alert_id))
                cur.execute(f"UPDATE fare_alerts SET {', '.join(set_clauses)} WHERE id = %s", tuple(params))

            cur.execute("SELECT id, target_fare, status, notes FROM fare_alerts WHERE id = %s LIMIT 1", (int(alert_id),))
            updated = cur.fetchone()

    return {
        "id": int(updated["id"]),
        "target_fare": float(updated["target_fare"]),
        "status": updated["status"],
        "notes": updated.get("notes") or "",
    }


def delete_price_alert(alert_id: int, acting_user: dict) -> bool:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, user_id FROM fare_alerts WHERE id = %s LIMIT 1", (int(alert_id),))
            rec = cur.fetchone()
            if not rec:
                return False
            if _normalize_role(acting_user["role"]) != "Admin" and rec.get("user_id") != acting_user["user_id"]:
                raise PermissionError("You can only delete your own price alerts.")
            cur.execute("DELETE FROM fare_alerts WHERE id = %s", (int(alert_id),))
            return True


def get_live_route_summary(limit: int = 10) -> List[Dict[str, Any]]:
    """Aggregates top searched corridors and average predicted fares directly in MySQL using GROUP BY."""
    sql = """
        SELECT
            CONCAT(source_code, ' → ', dest_code) AS corridor,
            COUNT(*) AS searches,
            ROUND(AVG(predicted_fare), 2) AS avg_fare
        FROM flight_predictions
        GROUP BY source_code, dest_code
        ORDER BY searches DESC, MAX(id) DESC
        LIMIT %s
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (int(limit),))
            rows = cur.fetchall()
    return [
        {
            "corridor": r["corridor"],
            "searches": int(r["searches"]),
            "avg_fare": float(r["avg_fare"] or 0.0),
        }
        for r in rows
    ]


def get_model_benchmarks() -> List[Dict[str, Any]]:
    """Returns ML model benchmark metrics stored in MySQL for Analyst inspection."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT model_name, r2_score, mae, rmse, cv_r2_mean, cv_r2_std, feature_count, is_selected
                FROM model_benchmarks
                ORDER BY r2_score DESC
                """
            )
            rows = cur.fetchall()
    return [
        {
            "model_name": r["model_name"],
            "r2_score": round(float(r["r2_score"]), 4),
            "mae": round(float(r["mae"]), 2),
            "rmse": round(float(r["rmse"]), 2),
            "cv_r2_mean": round(float(r["cv_r2_mean"]), 4) if r.get("cv_r2_mean") is not None else None,
            "cv_r2_std": round(float(r["cv_r2_std"]), 4) if r.get("cv_r2_std") is not None else None,
            "feature_count": int(r.get("feature_count", 166)),
            "is_selected": bool(r.get("is_selected", False)),
        }
        for r in rows
    ]


def get_database_status() -> Dict[str, Any]:
    tables = [
        "users",
        "airports_master",
        "airlines_master",
        "flight_predictions",
        "fare_alerts",
        "model_benchmarks",
    ]
    counts: Dict[str, int] = {}
    with get_connection() as conn:
        with conn.cursor() as cur:
            for tbl in tables:
                cur.execute(f"SELECT COUNT(*) AS cnt FROM `{tbl}`")
                counts[tbl] = int(cur.fetchone()["cnt"])

    recent = [
        {
            "id": p["id"],
            "corridor": f"{p['source_code']} → {p['dest_code']}",
            "airline": p["airline"],
            "journey_date": p["journey_date"],
            "predicted_fare": p["predicted_fare"],
            "created_at": p["created_at"],
        }
        for p in fetch_predictions(limit=5)
    ]

    return {
        "database_engine": active_db_type,
        "database_name": MYSQL_DB,
        "normalization": "MySQL 8.0 3NF Relational Schema (6 Normalized Tables + Foreign Keys + Indexes)",
        "total_logged_predictions": counts["flight_predictions"],
        "table_counts": counts,
        "recent_predictions": recent,
        "live_route_summary": get_live_route_summary(),
        "schema_tables": [
            {
                "table": "users",
                "pk": "id (AUTO_INCREMENT)",
                "fks": "Root Stakeholder Entity",
                "cols": "full_name, email (UNIQUE), password_hash, role (ENUM), created_at",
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
                "pk": "airline_id (AUTO_INCREMENT)",
                "fks": "Master Carrier Lookup",
                "cols": "airline_name (UNIQUE), carrier_code (UNIQUE), airline_tier",
                "rows": counts["airlines_master"],
            },
            {
                "table": "flight_predictions",
                "pk": "id (AUTO_INCREMENT)",
                "fks": "user_id -> users.id, airline_id -> airlines_master.airline_id, source_code/dest_code -> airports_master.airport_code",
                "cols": "route_str, additional_info, journey_date, duration_mins, predicted_fare, fare_lower, fare_upper, notes",
                "rows": counts["flight_predictions"],
            },
            {
                "table": "fare_alerts",
                "pk": "id (AUTO_INCREMENT)",
                "fks": "user_id -> users.id, prediction_id -> flight_predictions.id, airline_id, source_code, dest_code",
                "cols": "journey_date, estimated_fare, target_fare, status (ENUM), notes",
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
