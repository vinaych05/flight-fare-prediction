# Viva Defense Guide & Complete Technical Reference — FareLens
**Project:** FareLens — Airfare Price Estimation & Pattern Analysis  
**Team (Group G1716):** Cheekati Vinay, Bommineni Lokesh Narayana, Devarshetty Karthik Datta, Kamboji Sai Dhanush Kumar  
**Mentor:** Padma Priya T  
**Evaluation Rubric:** B.Tech II-I (KR24) SDC-I A.Y 2026-27 (40 Marks: 5 Presentation + 20 Code Execution + 5 Database Design + 5 Stakeholder Usage + 5 Project Innovation)

---

## 1. End-to-End Architecture Flow
1. **Frontend (`frontend/`):** Semantic HTML5, custom CSS tokens (Warm Ivory `#F7F3EB`, Deep Twilight Navy `#0D233A`, Terracotta `#C84B24`), Vanilla JS (`script.js`). Three views: **Search Flights**, **Price Insights**, **Watchlist & History** (plus `/terms` and `/privacy`).
2. **Backend API (`backend/main.py` & `backend/security.py`):** FastAPI + Pydantic validation + PBKDF2-HMAC-SHA256 & HS256 JWT RBAC. Parallel client requests call `/api/predict`, `/api/compare-dates`, `/api/compare-windows`, and `/api/compare-airlines`.
3. **ML Engine (`models/train_models.py`):** Leak-free 166-feature Scikit-Learn `ColumnTransformer` + `Pipeline` trained on `10,462` deduplicated domestic itineraries.
4. **Cloud Database (`database/db.py`):** Live **MongoDB Atlas** (`flight_fare_db`) via PyMongo with normalized reference collections and atomic counters.

---

## 2. Database Design & Normalization (5 Marks)
Even though **MongoDB Atlas** is a document database, we prevented data duplication and anomalies by structuring `flight_fare_db` as **normalized reference collections**:
- **`users`**: Stores unique account identities (`id`, unique index on `email`, salted `password_hash`, `role`: `Traveler`, `Analyst`, `Admin`).
- **`airports_master`**: Lookup reference for IATA codes (`BLR`, `DEL`, `CCU`, `MAA`, `BOM`, `COK`, `HYD`) and states (unique index on `airport_code`).
- **`airlines_master`**: Lookup reference for carrier IDs, codes (`6E`, `AI`, `UK`, `SG`), and service tiers (unique indexes on `airline_name`, `carrier_code`).
- **`flight_predictions`**: Transaction log referencing `user_id`, `airline_id`, `source_code`, and `dest_code` instead of duplicating full carrier/airport metadata on every document.
- **`fare_alerts`**: User watchlist targets referencing `user_id` and `prediction_id`, with automatic `Active` / `Target Met` recalculation.
- **`model_benchmarks`**: Persists training scores (`R²`, `MAE`, `RMSE`, 5-Fold CV) for all 7 benchmarked algorithms.
- **`counters`**: Atomic `$inc` ID generator (`find_one_and_update`) for concurrency-safe sequential IDs.

**Live Verification during Evaluation:** Run `python view_database.py --watch` to inspect real-time Atlas counts and newly logged predictions alongside CRUD operations (`/api/history*`, `/api/alerts*`).

---

## 3. Machine Learning Benchmarks & Formulas (`models/model_metrics.json`)

| Algorithm | $R^2$ Score | MAE (₹) | RMSE (₹) | Status |
|---|---:|---:|---:|---|
| Linear Regression | 71.75% | ₹1,544.89 | ₹2,426.81 | Baseline linear |
| Ridge Regression | 71.74% | ₹1,547.69 | ₹2,427.30 | Regularized linear |
| Decision Tree Regressor | 81.75% | ₹759.91 | ₹1,950.83 | Single tree |
| KNN Regressor (Scaled) | 81.24% | ₹1,115.17 | ₹1,977.92 | Distance-based |
| SVR (RBF Scaled) | 84.95% | ₹829.98 | ₹1,771.31 | Kernel margin |
| Random Forest (Baseline) | 90.16% | ₹616.54 | ₹1,432.20 | Ensemble |
| **Random Forest (Tuned Final)** | **90.08%** | **₹616.79** | **₹1,438.42** | **Selected (`5-Fold CV R² = 89.88% ± 1.58%`)** |

### Why Leak-Free Pipeline Matters
All scaling (`StandardScaler`) and one-hot encoding (`OneHotEncoder(handle_unknown="ignore")`) happen **inside** the Scikit-Learn `Pipeline` fit strictly on the training split—guaranteeing zero data leakage into the validation/test set, improving held-out $R^2$ from ~81% (naive 28-feature setup) to **90.08%** across **166 encoded features** (`83.4%` predictions within `₹1,000`, `90.2%` within `₹1,500`).

---

## 4. Stakeholder Roles & Real-World Workflow (5 Marks)
1. **Guest / Traveler:** Searches routes with zero forced presets, inspects fair-price range (`250-tree P15–P85`), XAI factor ledger, 7-day calendar, 5-slot AM/PM Time-of-Day fare comparison (including computed arrival windows like `5 AM – 8 AM` + `6h 15m` → `11:15 AM – 2:15 PM`), compares all airlines, saves watchlist target alerts, annotates trip notes, and deletes own entries.
2. **Analyst:** Reviews dataset-wide patterns in **Price Insights** and exports filtered history across corridors via CSV (`/api/history/export`).
3. **Admin:** Exercises full oversight over logs/alerts plus dedicated **Admin Console** access (`/api/admin/users` to manage stakeholder roles with self-demotion protection, and `/api/admin/airlines` to register new carriers).

---

## 5. High-Probability Examiner Questions & Defenses

### Q1. "Why don't you let users enter exact minutes like `09:12 AM`?"
**Answer:** Without a paid live GDS airline feed, allowing arbitrary minute inputs creates the false impression that a flight operates at `09:12 AM`. Instead, **FareLens** estimates prices across India's 5 standard AM/PM departure windows (`5 AM – 8 AM`, `8 AM – 12 PM`, `12 PM – 4 PM`, `4 PM – 9 PM`, `9 PM – 5 AM`), calculates the resulting arrival window using route duration (`5 AM – 8 AM` + `~6h 15m` = `11:15 AM – 2:15 PM`), and displays live comparative fares across all 5 departure banks in the results.

### Q2. "How does your project avoid the '-5M simple input-and-prediction' penalty?"
**Answer:** It goes far beyond taking inputs and printing one number:
1. **Vectorized Batch Analytics:** Every search fires 3 parallel multi-prediction endpoints across dates (`7` days), departure windows (`5` banks), and airlines (`8+` carriers).
2. **XAI & Uncertainty Band:** Evaluates all `250` trees for a P15–P85 market confidence gauge and decomposes cost into base corridor, carrier tier, layover UDF fees, and departure rush effects.
3. **Persistent Cloud Platform:** Normalized MongoDB Atlas schema, JWT authentication, 3-role RBAC, watchlist CRUD, and CSV injection protection.

### Q3. "Why is `Jet Airways Business` shown in a footnote instead of crushing the Price Insights bar chart?"
**Answer:** Only 6 out of 10,462 dataset flights are `Jet Airways Business` (`avg ₹72,949`). Plotting that 6-flight outlier on a linear axis squishes major airlines (`IndiGo`, `Air India`, `SpiceJet`) down to ~12% slivers. Filtering the main bar comparison to carriers with `count >= 50` while transparently documenting specialty cabins in the footnote gives honest, readable visual comparison.

### Q4. "What security protections exist in the backend?"
**Answer:** Salted PBKDF2-HMAC-SHA256 (`120,000` iterations) password hashes, HS256 signed JWTs checked against live `is_active` and `role` in MongoDB, ownership checks preventing users from modifying guest or other users' records, self-demotion guard on Admins, and formula-injection neutralization (`'`, `+`, `-`, `=`, `@`) on CSV exports.

---

## 6. Quick Evaluation Commands
```bash
python run.py                      # Start FareLens at http://127.0.0.1:8000
python view_database.py --watch    # Live MongoDB Atlas auditor terminal
pytest tests/test_suite.py -v      # Run all 10 automated verification tests
```
