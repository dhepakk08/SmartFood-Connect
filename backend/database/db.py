import sqlite3
import os
from pathlib import Path

DB_FILE = Path(__file__).resolve().parent / "smart_food.db"

def get_db_connection():
    conn = sqlite3.connect(DB_FILE, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.executescript('''
    -- Users Table
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('restaurant', 'bulk_provider', 'ngo_shelter', 'secondary_buyer', 'driver', 'admin')),
        phone TEXT,
        is_approved INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    -- Organizations Table
    CREATE TABLE IF NOT EXISTS organizations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL UNIQUE,
        org_name TEXT NOT NULL,
        org_type TEXT NOT NULL, -- e.g. restaurant, college_mess, hostel, caterer, shelter, farm, compost_facility, biodiesel_processor
        address TEXT,
        city TEXT,
        latitude REAL,
        longitude REAL,
        operating_hours TEXT,
        capacity_desc TEXT,
        accepted_categories TEXT, -- comma-separated category IDs for secondary buyers / NGOs
        pickup_instructions TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    -- Driver Profiles Table
    CREATE TABLE IF NOT EXISTS driver_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL UNIQUE,
        vehicle_type TEXT, -- bicycle, motorbike, van, refrigerated_truck
        capacity_kg REAL DEFAULT 50.0,
        operating_area TEXT,
        availability_status TEXT DEFAULT 'available' CHECK(availability_status IN ('available', 'busy', 'offline')),
        total_credits REAL DEFAULT 0.0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    -- Menu Items Table (for Restaurants)
    CREATE TABLE IF NOT EXISTS menu_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        item_name TEXT NOT NULL,
        category TEXT NOT NULL,
        standard_price REAL DEFAULT 0.0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    -- Restaurant Daily Sales & Demand Data (Synthetic/Historical)
    CREATE TABLE IF NOT EXISTS restaurant_sales (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        item_id INTEGER NOT NULL,
        sale_date DATE NOT NULL,
        day_of_week INTEGER NOT NULL, -- 0=Mon, 6=Sun
        quantity_prepared REAL NOT NULL,
        quantity_sold REAL NOT NULL,
        surplus_generated REAL NOT NULL,
        price REAL NOT NULL,
        is_weekend INTEGER NOT NULL DEFAULT 0,
        is_holiday INTEGER NOT NULL DEFAULT 0,
        promotion INTEGER NOT NULL DEFAULT 0,
        weather_cond TEXT DEFAULT 'Clear',
        is_synthetic INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(item_id) REFERENCES menu_items(id) ON DELETE CASCADE,
        UNIQUE(user_id, item_id, sale_date)
    );

    -- Demand Predictions Cache / Log
    CREATE TABLE IF NOT EXISTS demand_predictions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        item_id INTEGER NOT NULL,
        forecast_date DATE NOT NULL,
        predicted_demand REAL NOT NULL,
        suggested_prep REAL NOT NULL,
        safety_buffer_pct REAL DEFAULT 15.0,
        model_name TEXT DEFAULT 'RandomForestRegressor',
        is_synthetic INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(item_id) REFERENCES menu_items(id) ON DELETE CASCADE
    );

    -- Food Listings Table
    CREATE TABLE IF NOT EXISTS food_listings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        category TEXT NOT NULL CHECK(category IN ('human_edible', 'suitable_non_human', 'organic_residuals', 'used_cooking_oil')),
        total_quantity REAL NOT NULL,
        available_quantity REAL NOT NULL,
        unit TEXT NOT NULL, -- meals, kg, liters, crates
        transfer_price REAL DEFAULT 0.0, -- provider-set affordable price per unit
        service_fee REAL DEFAULT 0.0,
        preparation_time TIMESTAMP,
        pickup_deadline TIMESTAMP NOT NULL,
        storage_handling_notes TEXT,
        allergens TEXT,
        intended_recovery_pathway TEXT, -- Human Consumption, Animal Feed, Compost, Biogas, Biodiesel
        eligibility_confirmed INTEGER DEFAULT 0, -- Confirmation of compliance with safety/segregation rules
        status TEXT DEFAULT 'Available' CHECK(status IN ('Draft', 'Available', 'Partially Reserved', 'Fully Reserved', 'Expired', 'Withdrawn', 'Completed')),
        address TEXT,
        city TEXT,
        latitude REAL,
        longitude REAL,
        is_synthetic INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(provider_id) REFERENCES users(id) ON DELETE CASCADE
    );

    -- Buyer Requests (Orders)
    CREATE TABLE IF NOT EXISTS buyer_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        listing_id INTEGER NOT NULL,
        buyer_id INTEGER NOT NULL,
        requested_quantity REAL NOT NULL,
        unit_price REAL NOT NULL,
        total_price REAL NOT NULL,
        service_fee REAL DEFAULT 0.0,
        status TEXT DEFAULT 'Requested' CHECK(status IN ('Requested', 'Accepted', 'Rejected', 'Driver Needed', 'Driver Assigned', 'Ready for Pickup', 'Picked Up', 'Delivered', 'Completed', 'Cancelled')),
        collection_type TEXT DEFAULT 'Delivery' CHECK(collection_type IN ('Delivery', 'Self-Pickup')),
        buyer_notes TEXT,
        provider_notes TEXT,
        pickup_code TEXT,
        delivery_code TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(listing_id) REFERENCES food_listings(id) ON DELETE CASCADE,
        FOREIGN KEY(buyer_id) REFERENCES users(id) ON DELETE CASCADE
    );

    -- Deliveries Table
    CREATE TABLE IF NOT EXISTS deliveries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id INTEGER NOT NULL UNIQUE,
        driver_id INTEGER,
        estimated_distance_km REAL DEFAULT 0.0,
        credits_awarded REAL DEFAULT 0.0,
        pickup_confirmed_at TIMESTAMP,
        delivered_at TIMESTAMP,
        status TEXT DEFAULT 'Unassigned' CHECK(status IN ('Unassigned', 'Assigned', 'In Transit', 'Completed', 'Cancelled')),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(request_id) REFERENCES buyer_requests(id) ON DELETE CASCADE,
        FOREIGN KEY(driver_id) REFERENCES users(id) ON DELETE SET NULL
    );

    -- Delivery Audit Events
    CREATE TABLE IF NOT EXISTS delivery_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        delivery_id INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        event_notes TEXT,
        recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(delivery_id) REFERENCES deliveries(id) ON DELETE CASCADE
    );

    -- Driver Credit Ledger
    CREATE TABLE IF NOT EXISTS driver_credit_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        driver_id INTEGER NOT NULL,
        delivery_id INTEGER,
        amount REAL NOT NULL,
        transaction_type TEXT NOT NULL CHECK(transaction_type IN ('EARNED', 'PENDING', 'REDEEMED', 'ADJUSTED')),
        description TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(driver_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(delivery_id) REFERENCES deliveries(id) ON DELETE SET NULL
    );

    -- Credit Redemption Requests
    CREATE TABLE IF NOT EXISTS credit_redemption_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        driver_id INTEGER NOT NULL,
        credits_requested REAL NOT NULL,
        status TEXT DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'APPROVED', 'REJECTED')),
        admin_notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(driver_id) REFERENCES users(id) ON DELETE CASCADE
    );

    -- In-App Notifications
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        link TEXT,
        is_read INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    -- Audit Events
    CREATE TABLE IF NOT EXISTS audit_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        action TEXT NOT NULL,
        details TEXT,
        ip_address TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    ''')

    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    print("Database schema successfully initialized.")
