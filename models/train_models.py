"""
Flight Fare Prediction - Leak-Free Production ML Training & EDA Pipeline
Project: Airfare Price Estimation and Fare Pattern Analysis-II (AeroPrice AI)
"""

import os
import json
import numpy as np
import pandas as pd
import joblib
from sklearn.model_selection import train_test_split, RandomizedSearchCV, cross_val_score
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.tree import DecisionTreeRegressor
from sklearn.neighbors import KNeighborsRegressor
from sklearn.svm import SVR
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import r2_score, mean_absolute_error, mean_squared_error

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(BASE_DIR, "data", "Data_Train.csv")
MODELS_DIR = os.path.join(BASE_DIR, "models")
os.makedirs(MODELS_DIR, exist_ok=True)


def parse_duration(duration_str: str) -> int:
    hours = 0
    mins = 0
    for part in str(duration_str).split():
        if "h" in part:
            hours = int(part.replace("h", ""))
        elif "m" in part:
            mins = int(part.replace("m", ""))
    return hours * 60 + mins


def main():
    print("=" * 68)
    print("AeroPrice AI - Leak-Free 167-Feature ML Training & EDA Pipeline")
    print("=" * 68)

    df = pd.read_csv(DATA_PATH)
    raw_count = len(df)
    print(f"Raw records loaded: {raw_count}")

    # 1. Clean nulls, normalize synonyms, drop exact duplicates
    df.dropna(inplace=True)
    after_null_count = len(df)
    df["Destination"] = df["Destination"].replace("New Delhi", "Delhi")
    df["Additional_Info"] = df["Additional_Info"].replace("No Info", "No info")
    df.drop_duplicates(inplace=True)
    df.reset_index(drop=True, inplace=True)
    clean_count = len(df)
    duplicates_removed = after_null_count - clean_count
    print(f"Cleaned records: {clean_count} (nulls dropped: {raw_count - after_null_count}, duplicates removed: {duplicates_removed})")

    # 2. Feature engineering from raw columns
    j_dt = pd.to_datetime(df["Date_of_Journey"], format="%d/%m/%Y")
    df["Journey_day"] = j_dt.dt.day
    df["Journey_month"] = j_dt.dt.month
    df["Journey_weekday"] = j_dt.dt.weekday

    dep_dt = pd.to_datetime(df["Dep_Time"], format="%H:%M")
    df["Dep_hour"] = dep_dt.dt.hour
    df["Dep_min"] = dep_dt.dt.minute

    arr_dt = pd.to_datetime(df["Arrival_Time"].str.split(" ").str[0], format="%H:%M")
    df["Arrival_hour"] = arr_dt.dt.hour
    df["Arrival_min"] = arr_dt.dt.minute

    df["Duration_mins"] = df["Duration"].apply(parse_duration)

    stops_map = {"non-stop": 0, "1 stop": 1, "2 stops": 2, "3 stops": 3, "4 stops": 4}
    df["Total_Stops_Num"] = df["Total_Stops"].map(stops_map).astype(int)

    numeric_cols = [
        "Total_Stops_Num",
        "Journey_day",
        "Journey_month",
        "Journey_weekday",
        "Dep_hour",
        "Dep_min",
        "Arrival_hour",
        "Arrival_min",
        "Duration_mins",
    ]
    categorical_cols = ["Airline", "Source", "Destination", "Route", "Additional_Info"]
    feature_cols = numeric_cols + categorical_cols

    X = df[feature_cols]
    y = df["Price"].astype(float)

    # 3. Train/Test Split BEFORE fitting any encoder or scaler (Zero Data Leakage)
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
    print(f"Train shape: {X_train.shape}, Test shape: {X_test.shape}")

    def build_preprocessor(scale_numeric: bool = False) -> ColumnTransformer:
        num_transformer = StandardScaler() if scale_numeric else "passthrough"
        return ColumnTransformer(
            transformers=[
                ("num", num_transformer, numeric_cols),
                ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), categorical_cols),
            ],
            remainder="drop",
        )

    # 4. Benchmark 6 Algorithms
    candidate_models = {
        "Linear Regression": (LinearRegression(), True),
        "Ridge Regression": (Ridge(alpha=1.0), True),
        "Decision Tree": (DecisionTreeRegressor(random_state=42, max_depth=16), False),
        "KNN Regressor (Scaled)": (KNeighborsRegressor(n_neighbors=7, n_jobs=-1), True),
        "SVR (RBF Scaled)": (SVR(C=5000.0, gamma="scale"), True),
        "Random Forest (Baseline)": (RandomForestRegressor(n_estimators=150, random_state=42, n_jobs=-1), False),
    }

    comparison_results = {}
    for name, (estimator, scale_num) in candidate_models.items():
        pipe = Pipeline([
            ("prep", build_preprocessor(scale_numeric=scale_num)),
            ("model", estimator),
        ])
        pipe.fit(X_train, y_train)
        y_pred = pipe.predict(X_test)
        r2 = r2_score(y_test, y_pred)
        mae = mean_absolute_error(y_test, y_pred)
        rmse = float(np.sqrt(mean_squared_error(y_test, y_pred)))
        comparison_results[name] = {
            "R2_Score": round(float(r2), 4),
            "MAE": round(float(mae), 2),
            "RMSE": round(float(rmse), 2),
            "CV_R2_Mean": None,
            "CV_R2_Std": None,
            "Selected": False,
        }
        print(f"  [{name}] -> R2: {r2:.4f} | MAE: Rs.{mae:.2f} | RMSE: Rs.{rmse:.2f}")

    # 5. Hyperparameter Tuning for Tuned Random Forest Pipeline
    print("\nTuning Final Random Forest Pipeline via RandomizedSearchCV...")
    rf_pipe = Pipeline([
        ("prep", build_preprocessor(scale_numeric=False)),
        ("model", RandomForestRegressor(random_state=42, n_jobs=-1)),
    ])
    param_dist = {
        "model__n_estimators": [200, 250],
        "model__max_depth": [25, 35, None],
        "model__min_samples_split": [2, 3, 5],
        "model__min_samples_leaf": [1, 2],
    }
    search = RandomizedSearchCV(
        estimator=rf_pipe,
        param_distributions=param_dist,
        n_iter=6,
        scoring="r2",
        cv=3,
        random_state=42,
        n_jobs=-1,
        verbose=1,
    )
    search.fit(X_train, y_train)
    best_pipe = search.best_estimator_
    print(f"Best RF Params: {search.best_params_}")

    y_pred_tuned = best_pipe.predict(X_test)
    tuned_r2 = r2_score(y_test, y_pred_tuned)
    tuned_mae = mean_absolute_error(y_test, y_pred_tuned)
    tuned_rmse = float(np.sqrt(mean_squared_error(y_test, y_pred_tuned)))

    # 5-Fold Cross-Validation on full clean data for robust generalization metric
    cv_scores = cross_val_score(best_pipe, X, y, cv=5, scoring="r2", n_jobs=-1)
    cv_mean = float(np.mean(cv_scores))
    cv_std = float(np.std(cv_scores))

    # Error tolerance metrics on test set
    abs_err = np.abs(y_test.values - y_pred_tuned)
    pct_within_1000 = round(float(np.mean(abs_err <= 1000) * 100), 1)
    pct_within_1500 = round(float(np.mean(abs_err <= 1500) * 100), 1)

    print(f"\n[Random Forest (Tuned Final)] -> R2: {tuned_r2:.4f} | MAE: Rs.{tuned_mae:.2f} | RMSE: Rs.{tuned_rmse:.2f} | 5-Fold CV R2: {cv_mean:.4f} ± {cv_std:.4f}")

    comparison_results["Random Forest (Tuned Final)"] = {
        "R2_Score": round(float(tuned_r2), 4),
        "MAE": round(float(tuned_mae), 2),
        "RMSE": round(float(tuned_rmse), 2),
        "CV_R2_Mean": round(cv_mean, 4),
        "CV_R2_Std": round(cv_std, 4),
        "Pct_Within_1000": pct_within_1000,
        "Pct_Within_1500": pct_within_1500,
        "Selected": True,
    }

    # 6. Extract encoded feature names & aggregated importances
    prep = best_pipe.named_steps["prep"]
    rf_model = best_pipe.named_steps["model"]
    ohe = prep.named_transformers_["cat"]
    encoded_cat_names = list(ohe.get_feature_names_out(categorical_cols))
    all_encoded_features = numeric_cols + encoded_cat_names

    importances = rf_model.feature_importances_
    grouped_imp = {
        "Duration": float(importances[numeric_cols.index("Duration_mins")]),
        "Journey_Day": float(importances[numeric_cols.index("Journey_day")]),
        "Journey_Month": float(importances[numeric_cols.index("Journey_month")]),
        "Journey_Weekday": float(importances[numeric_cols.index("Journey_weekday")]),
        "Total_Stops": float(importances[numeric_cols.index("Total_Stops_Num")]),
        "Departure_Arrival_Time": float(
            importances[numeric_cols.index("Dep_hour")]
            + importances[numeric_cols.index("Dep_min")]
            + importances[numeric_cols.index("Arrival_hour")]
            + importances[numeric_cols.index("Arrival_min")]
        ),
        "Airline": 0.0,
        "Source": 0.0,
        "Destination": 0.0,
        "Route": 0.0,
        "Additional_Info": 0.0,
    }
    offset = len(numeric_cols)
    for idx, fname in enumerate(encoded_cat_names):
        imp_val = float(importances[offset + idx])
        if fname.startswith("Airline_"):
            grouped_imp["Airline"] += imp_val
        elif fname.startswith("Source_"):
            grouped_imp["Source"] += imp_val
        elif fname.startswith("Dest") or fname.startswith("Destination_"):
            grouped_imp["Destination"] += imp_val
        elif fname.startswith("Route_"):
            grouped_imp["Route"] += imp_val
        elif fname.startswith("Additional_Info_"):
            grouped_imp["Additional_Info"] += imp_val

    feature_importance_list = [
        {"feature": k, "importance_pct": round(v * 100, 1)}
        for k, v in sorted(grouped_imp.items(), key=lambda x: x[1], reverse=True)
    ]

    # 7. Compute Genuine EDA Stats from clean dataset
    airline_means = (
        df.groupby("Airline")["Price"]
        .agg(["mean", "count"])
        .sort_values("mean", ascending=False)
    )
    airline_stats = [
        {"airline": idx, "mean_fare": round(float(row["mean"]), 0), "count": int(row["count"])}
        for idx, row in airline_means.iterrows()
    ]

    stops_means = (
        df.groupby("Total_Stops_Num")["Price"]
        .agg(["mean", "count"])
        .sort_index()
    )
    stops_stats = [
        {"stops": int(idx), "mean_fare": round(float(row["mean"]), 0), "count": int(row["count"])}
        for idx, row in stops_means.iterrows()
    ]

    def time_bucket(h: int) -> str:
        if 5 <= h < 7:
            return "Early Morning (05-07)"
        if 7 <= h < 11:
            return "Morning Rush (07-11)"
        if 11 <= h < 17:
            return "Afternoon (11-17)"
        if 17 <= h < 21:
            return "Evening Peak (17-21)"
        return "Night / Red-Eye (21-05)"

    df["Dep_Window"] = df["Dep_hour"].apply(time_bucket)
    window_means = df.groupby("Dep_Window")["Price"].agg(["mean", "count"]).sort_values("mean", ascending=False)
    window_stats = [
        {"window": idx, "mean_fare": round(float(row["mean"]), 0), "count": int(row["count"])}
        for idx, row in window_means.iterrows()
    ]

    eda_stats = {
        "raw_records": raw_count,
        "clean_records": clean_count,
        "duplicates_removed": duplicates_removed,
        "encoded_features_count": len(all_encoded_features),
        "price_summary": {
            "mean": round(float(df["Price"].mean()), 0),
            "median": round(float(df["Price"].median()), 0),
            "min": round(float(df["Price"].min()), 0),
            "max": round(float(df["Price"].max()), 0),
        },
        "accuracy_bands": {
            "pct_within_1000": pct_within_1000,
            "pct_within_1500": pct_within_1500,
        },
        "feature_importances": feature_importance_list,
        "airline_stats": airline_stats,
        "stops_stats": stops_stats,
        "window_stats": window_stats,
    }

    # 8. Build Route Catalog from historical dataset
    route_catalog = {}
    for (src, dst, stp), grp in df.groupby(["Source", "Destination", "Total_Stops_Num"]):
        key = f"{src}|{dst}|{int(stp)}"
        top_routes = grp["Route"].value_counts().head(5).index.tolist()
        route_catalog[key] = top_routes

    # 9. Save artifacts
    with open(os.path.join(MODELS_DIR, "feature_names.json"), "w") as f:
        json.dump(all_encoded_features, f, indent=2)

    with open(os.path.join(MODELS_DIR, "model_metrics.json"), "w") as f:
        json.dump(comparison_results, f, indent=2)

    with open(os.path.join(MODELS_DIR, "eda_stats.json"), "w") as f:
        json.dump(eda_stats, f, indent=2)

    with open(os.path.join(MODELS_DIR, "route_catalog.json"), "w") as f:
        json.dump(route_catalog, f, indent=2)

    model_path = os.path.join(MODELS_DIR, "flight_rf_model.pkl")
    joblib.dump(best_pipe, model_path, compress=3)
    print(f"Saved leak-free Pipeline ({len(all_encoded_features)} features) -> {model_path}")
    print("Training & EDA extraction complete!")


if __name__ == "__main__":
    main()
