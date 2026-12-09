import random
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
import joblib
from pathlib import Path
import json

from backend.database.db import get_db_connection

MODEL_DIR = Path(__file__).resolve().parent.parent / "model"
MODEL_DIR.mkdir(parents=True, exist_ok=True)
MODEL_FILE = MODEL_DIR / "demand_model.pkl"
META_FILE = MODEL_DIR / "model_metadata.json"

SYNTHETIC_MENU_ITEMS = [
    {"name": "South Indian Thali Meal", "category": "Meals", "price": 120.0, "base_demand": 85},
    {"name": "Paneer Butter Masala Combo", "category": "Curry/Combos", "price": 180.0, "base_demand": 55},
    {"name": "Vegetable Biryani Pack", "category": "Rice/Biryani", "price": 150.0, "base_demand": 70},
    {"name": "Fresh Chapati (Set of 4)", "category": "Breads", "price": 40.0, "base_demand": 110},
    {"name": "Dal Tadka Large Container", "category": "Curry/Combos", "price": 100.0, "base_demand": 60}
]

def generate_synthetic_historical_data(user_id=1, days=120, seed=42):
    """
    Generates synthetic historical sales and unconstrained demand records.
    Explicitly labeled as synthetic demonstration records.
    Uses chronological time series with day-of-week, weekend, promotion, and seasonal trends.
    """
    np.random.seed(seed)
    random.seed(seed)
    conn = get_db_connection()
    cursor = conn.cursor()

    # Ensure menu items exist
    existing_items = cursor.execute("SELECT id, item_name, standard_price FROM menu_items WHERE user_id = ?", (user_id,)).fetchall()
    item_map = {row['item_name']: row['id'] for row in existing_items}

    if not item_map:
        for it in SYNTHETIC_MENU_ITEMS:
            cursor.execute(
                "INSERT INTO menu_items (user_id, item_name, category, standard_price) VALUES (?, ?, ?, ?)",
                (user_id, it["name"], it["category"], it["price"])
            )
        conn.commit()
        existing_items = cursor.execute("SELECT id, item_name, standard_price FROM menu_items WHERE user_id = ?", (user_id,)).fetchall()
        item_map = {row['item_name']: row['id'] for row in existing_items}

    start_date = datetime.now() - timedelta(days=days)
    records = []

    for d in range(days):
        current_date = start_date + timedelta(days=d)
        date_str = current_date.strftime("%Y-%m-%d")
        day_of_week = current_date.weekday() # 0 = Monday, 6 = Sunday
        is_weekend = 1 if day_of_week in [5, 6] else 0
        is_holiday = 1 if (d % 30 == 0) else 0

        for it in SYNTHETIC_MENU_ITEMS:
            item_id = item_map[it["name"]]
            base = it["base_demand"]
            # Weekend multiplier
            weekend_boost = 1.35 if is_weekend else 1.0
            # Holiday multiplier
            holiday_boost = 1.25 if is_holiday else 1.0
            # Promotion effect
            promo = 1 if (day_of_week == 2 and random.random() > 0.4) else 0
            promo_boost = 1.2 if promo else 1.0
            # Noise factor
            noise = np.random.normal(0, base * 0.08)

            unconstrained_demand = max(10, int(base * weekend_boost * holiday_boost * promo_boost + noise))
            
            # Preparation decision (historically restaurants often over-prepare or under-prepare)
            prep_buffer = np.random.uniform(1.05, 1.25)
            quantity_prepared = int(unconstrained_demand * prep_buffer)
            # Quantity sold is constrained by preparation
            quantity_sold = min(quantity_prepared, unconstrained_demand)
            surplus_generated = max(0, quantity_prepared - quantity_sold)

            records.append({
                "user_id": user_id,
                "item_id": item_id,
                "sale_date": date_str,
                "day_of_week": day_of_week,
                "quantity_prepared": float(quantity_prepared),
                "quantity_sold": float(quantity_sold),
                "surplus_generated": float(surplus_generated),
                "price": it["price"],
                "is_weekend": is_weekend,
                "is_holiday": is_holiday,
                "promotion": promo,
                "weather_cond": "Clear" if random.random() > 0.2 else "Rainy",
                "is_synthetic": 1
            })

    # Upsert into restaurant_sales
    for r in records:
        cursor.execute('''
            INSERT OR REPLACE INTO restaurant_sales 
            (user_id, item_id, sale_date, day_of_week, quantity_prepared, quantity_sold, surplus_generated, price, is_weekend, is_holiday, promotion, weather_cond, is_synthetic)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            r["user_id"], r["item_id"], r["sale_date"], r["day_of_week"],
            r["quantity_prepared"], r["quantity_sold"], r["surplus_generated"],
            r["price"], r["is_weekend"], r["is_holiday"], r["promotion"],
            r["weather_cond"], r["is_synthetic"]
        ))

    conn.commit()
    conn.close()
    return len(records)

def train_and_evaluate_demand_models(user_id=1):
    """
    Trains Next-Day Restaurant Demand Prediction using strict chronological split:
    - Baseline: 7-day Moving Average / Same-day-last-week
    - Linear Regression
    - Random Forest Regressor
    Metrics evaluated: MAE, RMSE.
    """
    conn = get_db_connection()
    df = pd.read_sql_query('''
        SELECT rs.sale_date, rs.item_id, mi.item_name, rs.day_of_week, rs.price, 
               rs.is_weekend, rs.is_holiday, rs.promotion, rs.quantity_sold
        FROM restaurant_sales rs
        JOIN menu_items mi ON rs.item_id = mi.id
        WHERE rs.user_id = ?
        ORDER BY rs.sale_date ASC
    ''', conn, params=(user_id,))
    conn.close()

    if len(df) < 30:
        return {"error": "Insufficient historical sales records to train model (minimum 30 records required)."}

    df['sale_date'] = pd.to_datetime(df['sale_date'])
    
    # Feature Engineering strictly computed per item without future leakage
    df_list = []
    for item_id, group in df.groupby('item_id'):
        g = group.sort_values('sale_date').copy()
        g['lag_1'] = g['quantity_sold'].shift(1)
        g['lag_7'] = g['quantity_sold'].shift(7)
        g['rolling_mean_7'] = g['quantity_sold'].shift(1).rolling(window=7, min_periods=1).mean()
        g['rolling_mean_30'] = g['quantity_sold'].shift(1).rolling(window=30, min_periods=1).mean()
        df_list.append(g)

    featured_df = pd.concat(df_list).dropna().reset_index(drop=True)

    # Chronological Train-Test Split (Last 20% dates held out for testing)
    unique_dates = np.sort(featured_df['sale_date'].unique())
    split_idx = int(len(unique_dates) * 0.8)
    split_date = unique_dates[split_idx]

    train_data = featured_df[featured_df['sale_date'] < split_date]
    test_data = featured_df[featured_df['sale_date'] >= split_date]

    feature_cols = ['day_of_week', 'price', 'is_weekend', 'is_holiday', 'promotion', 'lag_1', 'lag_7', 'rolling_mean_7', 'rolling_mean_30']
    X_train = train_data[feature_cols]
    y_train = train_data['quantity_sold']
    X_test = test_data[feature_cols]
    y_test = test_data['quantity_sold']

    # 1. Baseline Model (Same day last week / lag_7)
    baseline_preds = test_data['lag_7']
    baseline_mae = float(mean_absolute_error(y_test, baseline_preds))
    baseline_rmse = float(root_mean_squared_error(y_test, baseline_preds))

    # 2. Linear Regression Model
    lr = LinearRegression()
    lr.fit(X_train, y_train)
    lr_preds = lr.predict(X_test)
    lr_mae = float(mean_absolute_error(y_test, lr_preds))
    lr_rmse = float(root_mean_squared_error(y_test, lr_preds))

    # 3. Random Forest Regressor
    rf = RandomForestRegressor(n_estimators=100, max_depth=8, random_state=42)
    rf.fit(X_train, y_train)
    rf_preds = rf.predict(X_test)
    rf_mae = float(mean_absolute_error(y_test, rf_preds))
    rf_rmse = float(root_mean_squared_error(y_test, rf_preds))

    # Save model and artifacts
    joblib.dump(rf, MODEL_FILE)

    metadata = {
        "model_type": "RandomForestRegressor",
        "trained_date": datetime.now().isoformat(),
        "train_samples": len(train_data),
        "test_samples": len(test_data),
        "feature_columns": feature_cols,
        "evaluation_metrics": {
            "baseline_lag7": {"mae": round(baseline_mae, 2), "rmse": round(baseline_rmse, 2)},
            "linear_regression": {"mae": round(lr_mae, 2), "rmse": round(lr_rmse, 2)},
            "random_forest": {"mae": round(rf_mae, 2), "rmse": round(rf_rmse, 2)}
        },
        "disclaimer": "Metrics calculated on synthetic demonstration dataset. Do not represent real restaurant transaction accuracy."
    }

    with open(META_FILE, "w") as f:
        json.dump(metadata, f, indent=2)

    return metadata

def predict_next_day_demand(user_id=1, target_date_str=None, safety_buffer_pct=15.0):
    """
    Generates next-day item-level restaurant demand predictions and safe preparation recommendations.
    Applies safety buffer clearly without concealing forecasting error.
    """
    if not MODEL_FILE.exists():
        train_and_evaluate_demand_models(user_id)

    model = joblib.load(MODEL_FILE)
    with open(META_FILE, "r") as f:
        meta = json.load(f)

    conn = get_db_connection()
    cursor = conn.cursor()

    menu_items = cursor.execute("SELECT id, item_name, category, standard_price FROM menu_items WHERE user_id = ?", (user_id,)).fetchall()
    
    if not target_date_str:
        target_date = datetime.now() + timedelta(days=1)
        target_date_str = target_date.strftime("%Y-%m-%d")
    else:
        target_date = datetime.strptime(target_date_str, "%Y-%m-%d")

    day_of_week = target_date.weekday()
    is_weekend = 1 if day_of_week in [5, 6] else 0
    is_holiday = 0 # Default non-holiday

    predictions = []

    for item in menu_items:
        # Fetch last 30 days of sales strictly prior to target date
        history = cursor.execute('''
            SELECT sale_date, quantity_sold FROM restaurant_sales
            WHERE user_id = ? AND item_id = ? AND sale_date < ?
            ORDER BY sale_date DESC LIMIT 30
        ''', (user_id, item["id"], target_date_str)).fetchall()

        if len(history) < 7:
            # Fallback if sparse history
            recent_sales = [h["quantity_sold"] for h in history] if history else [50.0]
            pred_demand = float(np.mean(recent_sales))
            lag1 = pred_demand
            lag7 = pred_demand
        else:
            sales_series = [h["quantity_sold"] for h in history]
            lag1 = sales_series[0]
            lag7 = sales_series[6] if len(sales_series) >= 7 else sales_series[-1]
            roll7 = float(np.mean(sales_series[:7]))
            roll30 = float(np.mean(sales_series))

            X_input = pd.DataFrame([{
                'day_of_week': day_of_week,
                'price': item['standard_price'],
                'is_weekend': is_weekend,
                'is_holiday': is_holiday,
                'promotion': 0,
                'lag_1': lag1,
                'lag_7': lag7,
                'rolling_mean_7': roll7,
                'rolling_mean_30': roll30
            }])

            pred_demand = float(model.predict(X_input[meta["feature_columns"]])[0])

        pred_demand = max(5.0, round(pred_demand, 1))
        # Compute suggested preparation with transparent safety buffer
        safety_multiplier = 1.0 + (safety_buffer_pct / 100.0)
        suggested_prep = round(pred_demand * safety_multiplier, 1)

        # Cache in demand_predictions table
        cursor.execute('''
            INSERT INTO demand_predictions 
            (user_id, item_id, forecast_date, predicted_demand, suggested_prep, safety_buffer_pct, model_name, is_synthetic)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        ''', (user_id, item["id"], target_date_str, pred_demand, suggested_prep, safety_buffer_pct, meta["model_type"]))

        predictions.append({
            "item_id": item["id"],
            "item_name": item["item_name"],
            "category": item["category"],
            "price": item["standard_price"],
            "forecast_date": target_date_str,
            "predicted_demand": pred_demand,
            "suggested_preparation": suggested_prep,
            "safety_buffer_pct": safety_buffer_pct,
            "recent_lag1": round(lag1, 1),
            "recent_lag7": round(lag7, 1)
        })

    conn.commit()
    conn.close()

    return {
        "forecast_date": target_date_str,
        "model_name": meta["model_type"],
        "metadata": meta["evaluation_metrics"],
        "predictions": predictions,
        "synthetic_notice": "Demonstration forecast based on synthetic restaurant sales. Confidence bounds are approximate."
    }
