# FareLens — Airfare Intelligence & ML Estimation Platform
**B.Tech II-I (KR24) SDC-I Project | Group G1716**

---

## Team Members (Group G1716)
- **25BD1A0589** - CHEEKATI VINAY
- **25BD1A0586** - BOMMINENI LOKESH NARAYANA
- **25BD1A058F** - DEVARSHETTY KARTHIK DATTA
- **25BD1A058Q** - KAMBOJI SAI DHANUSH KUMAR

**Mentor:** Padma Priya T  
**Tech Stack:** Python 3.14, FastAPI, Scikit-Learn (`Pipeline` + `ColumnTransformer`), Random Forest, MongoDB Atlas (`flight_fare_db`), HTML5, CSS3, Vanilla JavaScript

---

## Architecture & ML Pipeline Highlights
1. **Data Hygiene (`models/train_models.py`):** Cleaned `10,683` historical itineraries (`Data_Train.csv`), dropped nulls, normalized `"New Delhi"` → `"Delhi"` and `"No Info"` → `"No info"`, and removed `220` exact duplicates (`10,462` clean flights).
2. **Leak-Free Feature Engineering (`166` features):** `ColumnTransformer` + `Pipeline` with `StandardScaler` on continuous schedule/duration features (`Total_Stops_Num`, `Journey_day`, `Journey_month`, `Journey_weekday`, `Dep_hour`, `Dep_min`, `Arrival_hour`, `Arrival_min`, `Duration_mins`) and `OneHotEncoder(handle_unknown="ignore")` on `Airline`, `Source`, `Destination`, `Route`, and `Additional_Info`.
3. **7-Model Benchmarking & Selection:** Benchmarked Linear Regression, Ridge, Decision Tree, KNN, SVR, Baseline RF, and **Tuned Random Forest** (**$R^2 = 90.08\%$**, **$\text{MAE} = ₹616.79$**, **$\text{RMSE} = ₹1,438.42$**, 5-Fold CV $R^2 = 89.88\% \pm 1.58\%$; `83.4%` within ₹1,000 and `90.2%` within ₹1,500).
4. **Vectorized Comparators & XAI Engine (`backend/main.py`):**
   - **Single Inference + 250-Tree Percentile Band:** Outputs point estimate, P15–P85 market confidence gauge, factor decomposition ledger, and actionable tips.
   - **Batch Comparators:** 7-Day Flexible Calendar (`/api/compare-dates`), 5-Slot AM/PM Departure Window matrix (`/api/compare-windows` + calculated arrival window), and 8-Carrier comparison (`/api/compare-airlines`).
5. **Stakeholder RBAC (`Traveler`, `Analyst`, `Admin`):** PBKDF2-HMAC-SHA256 password hashing, HS256 JWT tokens, Watchlist Price Alert CRUD, Trip Note updates, CSV formula-safe export, and Admin user-role + airline management (`/api/admin/*`).

---

## Database Design (MongoDB Atlas — `flight_fare_db`)
Normalized reference collections connected via PyMongo (`database/db.py`) with unique indexes and atomic counters:
- `users` (`id`, unique `email`, salted `password_hash`, `role`: Traveler / Analyst / Admin)
- `airports_master` (unique `airport_code`, `city_name`, `state_name`)
- `airlines_master` (`airline_id`, unique `airline_name`, unique `carrier_code`, `airline_tier`)
- `flight_predictions` (itinerary logs linked by `user_id`, `airline_id`, `source_code`, `dest_code`, fare bounds, notes)
- `fare_alerts` (watchlist target price alerts linked to `user_id` and optional `prediction_id`)
- `model_benchmarks` (persisted metrics across all 7 evaluated ML algorithms)
- `counters` (atomic `$inc` sequences)

---

## How to Run Locally
```bash
# 1. Start the FastAPI web server
python run.py

# 2. Open in Browser
http://127.0.0.1:8000
http://127.0.0.1:8000/docs

# 3. Inspect Live MongoDB Atlas Records
python view_database.py --watch

# 4. Run Automated End-to-End Tests (10/10 cases)
pytest tests/test_suite.py -v

# 5. Re-train ML Pipeline (Optional)
python models/train_models.py
```

---

## Viva Preparation
See [`viva/VIVA_QUESTIONS_AND_ANSWERS.md`](viva/VIVA_QUESTIONS_AND_ANSWERS.md) for updated architecture explanations, benchmark formulas, MongoDB normalization defense, and evaluator Q&A.
