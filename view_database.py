"""
Live MongoDB Atlas Database Auditor & Evaluator Utility
Run while the web application is active to demonstrate live CRUD & normalized collections.

Usage:
    python view_database.py          (Displays latest MongoDB Atlas collections & records)
    python view_database.py --watch  (Live continuous monitor)
"""

import os
import sys
import time

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from database.db import db, fetch_predictions, get_database_status


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def render_table(limit: int = 15):
    db_info = get_database_status()
    counts = db_info.get("table_counts", {})
    records = fetch_predictions(limit=limit)

    print("=" * 108)
    print("                 FARELENS - LIVE MONGODB ATLAS AUDITOR (DATABASE DESIGN DELIVERABLE)")
    print("=" * 108)
    print(f" Engine Status  : {db_info.get('status', 'unknown').upper()}")
    print(f" Active Database: {db_info.get('database_engine')} [{db_info.get('database_name')}]")
    print(
        f" Collections    : users={counts.get('users', 0)} | airports={counts.get('airports_master', 0)} | "
        f"airlines={counts.get('airlines_master', 0)} | predictions={counts.get('flight_predictions', 0)} | "
        f"alerts={counts.get('fare_alerts', 0)} | benchmarks={counts.get('model_benchmarks', 0)}"
    )
    print(f" Snapshot Time  : {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print("-" * 108)

    header = f"{'ID':<6} | {'TIMESTAMP':<19} | {'USER':<12} | {'AIRLINE':<15} | {'ROUTE':<18} | {'STOPS':<7} | {'FARE':<14}"
    print(header)
    print("-" * 108)

    if not records:
        print(" [No prediction records found yet. Submit a search on http://127.0.0.1:8000]")
    else:
        for r in records:
            stops = "Direct" if r["total_stops"] == 0 else f"{r['total_stops']} stop"
            route = f"{r['source_code']} -> {r['dest_code']}"
            fare = f"Rs. {r['predicted_fare']:,.2f}"
            print(
                f"#{r['id']:<5} | {str(r['created_at'])[:19]:<19} | {r['user_label'][:12]:<12} | "
                f"{r['airline'][:15]:<15} | {route:<18} | {stops:<7} | {fare:<14}"
            )

    print("=" * 108)


if __name__ == "__main__":
    is_watch = "--watch" in sys.argv
    if is_watch:
        print("Starting Live Watch Mode... Press CTRL+C to exit.\n")
        try:
            while True:
                clear_screen()
                render_table(limit=15)
                print("\n[*] Live Watch Mode Active: Submit queries on the web app to see updates here.")
                time.sleep(2)
        except KeyboardInterrupt:
            print("\nExiting live watch.")
    else:
        render_table(limit=15)
        print("\nTip: Run 'python view_database.py --watch' for a live auto-updating monitor during evaluation.")
