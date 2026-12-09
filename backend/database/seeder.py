import random
from datetime import datetime, timedelta
from backend.database.db import get_db_connection, init_db
from backend.utils.helpers import hash_password, calculate_haversine_distance, calculate_driver_credits
from backend.services.demand_forecaster import generate_synthetic_historical_data, train_and_evaluate_demand_models

def seed_database():
    print("Initializing clean schema...")
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()

    # Clear existing demo data
    cursor.executescript('''
        DELETE FROM audit_events;
        DELETE FROM notifications;
        DELETE FROM credit_redemption_requests;
        DELETE FROM driver_credit_ledger;
        DELETE FROM delivery_events;
        DELETE FROM deliveries;
        DELETE FROM buyer_requests;
        DELETE FROM food_listings;
        DELETE FROM demand_predictions;
        DELETE FROM restaurant_sales;
        DELETE FROM menu_items;
        DELETE FROM driver_profiles;
        DELETE FROM organizations;
        DELETE FROM users;
    ''')

    print("Seeding demo users across all roles...")
    users_data = [
        # Admin
        {
            "name": "Platform Administrator",
            "email": "admin@smartfood.edu",
            "password": "AdminPassword123!",
            "role": "admin",
            "phone": "+91 98765 00000",
            "is_approved": 1
        },
        # Restaurants (Providers)
        {
            "name": "Green Leaf Bistro",
            "email": "greenleaf@restaurant.com",
            "password": "ProviderPassword123!",
            "role": "restaurant",
            "phone": "+91 98765 11111",
            "is_approved": 1,
            "org": {
                "org_name": "Green Leaf Bistro (Indiranagar)",
                "org_type": "Restaurant",
                "address": "100 Feet Road, Indiranagar",
                "city": "Bengaluru",
                "latitude": 12.9784,
                "longitude": 77.6408,
                "operating_hours": "11:00 AM - 11:00 PM",
                "capacity_desc": "Medium commercial kitchen",
                "pickup_instructions": "Back door service bay, contact store manager."
            }
        },
        {
            "name": "Campus Central Mess",
            "email": "mess@university.edu",
            "password": "ProviderPassword123!",
            "role": "bulk_provider",
            "phone": "+91 98765 22222",
            "is_approved": 1,
            "org": {
                "org_name": "University Central Dining Hall",
                "org_type": "College Mess / Bulk Caterer",
                "address": "South Campus Avenue",
                "city": "Bengaluru",
                "latitude": 12.9352,
                "longitude": 77.6245,
                "operating_hours": "07:00 AM - 10:00 PM",
                "capacity_desc": "High capacity institutional mess",
                "pickup_instructions": "Dining Hall Gate 3 loading dock."
            }
        },
        # NGOs & Shelters (Edible food recipients)
        {
            "name": "Hope Children & Elder Shelter",
            "email": "hope@shelter.org",
            "password": "ShelterPassword123!",
            "role": "ngo_shelter",
            "phone": "+91 98765 33333",
            "is_approved": 1,
            "org": {
                "org_name": "Hope Shelter Foundation",
                "org_type": "NGO / Shelter",
                "address": "Victoria Road, Ashok Nagar",
                "city": "Bengaluru",
                "latitude": 12.9698,
                "longitude": 77.6134,
                "operating_hours": "24/7 Service",
                "capacity_desc": "Serves 250 individuals daily",
                "accepted_categories": "human_edible"
            }
        },
        # Secondary Buyers (Non-edible recovery partners)
        {
            "name": "EcoBio Energy Solutions",
            "email": "ecobio@renewables.com",
            "password": "BuyerPassword123!",
            "role": "secondary_buyer",
            "phone": "+91 98765 44444",
            "is_approved": 1,
            "org": {
                "org_name": "EcoBio Waste-to-Energy Ltd",
                "org_type": "Biogas & Biodiesel Processor",
                "address": "Peenya Industrial Area",
                "city": "Bengaluru",
                "latitude": 13.0285,
                "longitude": 77.5197,
                "operating_hours": "08:00 AM - 08:00 PM",
                "capacity_desc": "Processes up to 5,000 kg organics & 1,000L UCO daily",
                "accepted_categories": "organic_residuals,used_cooking_oil"
            }
        },
        {
            "name": "GreenMeadow Livestock Farm",
            "email": "greenmeadow@farms.in",
            "password": "BuyerPassword123!",
            "role": "secondary_buyer",
            "phone": "+91 98765 55555",
            "is_approved": 1,
            "org": {
                "org_name": "GreenMeadow Dairy & Feed Farm",
                "org_type": "Livestock Feed Recovery Partner",
                "address": "Hesaraghatta Rural Zone",
                "city": "Bengaluru",
                "latitude": 13.1415,
                "longitude": 77.4912,
                "operating_hours": "06:00 AM - 06:00 PM",
                "capacity_desc": "Accepts suitable spent grain and food residuals up to 2,000 kg",
                "accepted_categories": "suitable_non_human,organic_residuals"
            }
        },
        # Delivery Driver
        {
            "name": "Ramesh Kumar (Eco Courier)",
            "email": "ramesh@driver.com",
            "password": "DriverPassword123!",
            "role": "driver",
            "phone": "+91 98765 66666",
            "is_approved": 1,
            "driver": {
                "vehicle_type": "Insulated Eco Van",
                "capacity_kg": 150.0,
                "operating_area": "Central & East Bengaluru",
                "availability_status": "available",
                "total_credits": 45.0
            }
        }
    ]

    user_id_map = {}
    for u in users_data:
        pwd_hash = hash_password(u["password"])
        cursor.execute('''
            INSERT INTO users (name, email, password_hash, role, phone, is_approved)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (u["name"], u["email"], pwd_hash, u["role"], u["phone"], u["is_approved"]))
        uid = cursor.lastrowid
        user_id_map[u["role"]] = uid
        if u["role"] == "restaurant":
            user_id_map["restaurant_id"] = uid
        elif u["role"] == "bulk_provider":
            user_id_map["bulk_id"] = uid
        elif u["role"] == "ngo_shelter":
            user_id_map["shelter_id"] = uid
        elif u["email"] == "ecobio@renewables.com":
            user_id_map["biogas_buyer_id"] = uid
        elif u["email"] == "greenmeadow@farms.in":
            user_id_map["farm_buyer_id"] = uid
        elif u["role"] == "driver":
            user_id_map["driver_id"] = uid

        if "org" in u:
            o = u["org"]
            cursor.execute('''
                INSERT INTO organizations (user_id, org_name, org_type, address, city, latitude, longitude, operating_hours, capacity_desc, accepted_categories, pickup_instructions)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (uid, o["org_name"], o["org_type"], o["address"], o["city"], o["latitude"], o["longitude"],
                  o.get("operating_hours", ""), o.get("capacity_desc", ""), o.get("accepted_categories", ""), o.get("pickup_instructions", "")))
        
        if "driver" in u:
            d = u["driver"]
            cursor.execute('''
                INSERT INTO driver_profiles (user_id, vehicle_type, capacity_kg, operating_area, availability_status, total_credits)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (uid, d["vehicle_type"], d["capacity_kg"], d["operating_area"], d["availability_status"], d["total_credits"]))

    conn.commit()

    print("Generating synthetic restaurant demand dataset (120 days) and training models...")
    generate_synthetic_historical_data(user_id=user_id_map["restaurant_id"], days=120)
    train_and_evaluate_demand_models(user_id=user_id_map["restaurant_id"])

    print("Seeding categorized food listings...")
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d 20:00:00")
    two_days = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d 18:00:00")

    listings = [
        # Human Edible (Green Leaf Bistro)
        {
            "provider_id": user_id_map["restaurant_id"],
            "title": "Prepared Vegetarian Meal Packs (Nutritious Thali)",
            "category": "human_edible",
            "total_quantity": 40.0,
            "available_quantity": 25.0, # 15 reserved
            "unit": "meals",
            "transfer_price": 25.0, # Affordable subsidized price per meal
            "service_fee": 2.0,
            "pickup_deadline": tomorrow,
            "storage_handling_notes": "Chilled below 4C immediately after cooking; reheat thoroughly before serving.",
            "allergens": "Contains Dairy (Paneer/Ghee)",
            "intended_recovery_pathway": "Human Consumption",
            "eligibility_confirmed": 1,
            "status": "Partially Reserved",
            "address": "100 Feet Road, Indiranagar",
            "city": "Bengaluru",
            "latitude": 12.9784,
            "longitude": 77.6408
        },
        # Human Edible (Campus Mess)
        {
            "provider_id": user_id_map["bulk_id"],
            "title": "Fresh Surplus Chapati & Steamed Rice Pots",
            "category": "human_edible",
            "total_quantity": 60.0,
            "available_quantity": 50.0, # 10 reserved in pending Requested sample
            "unit": "meals",
            "transfer_price": 15.0,
            "service_fee": 1.5,
            "pickup_deadline": tomorrow,
            "storage_handling_notes": "Insulated food warmer containers, sanitized stainless steel vessels.",
            "allergens": "Wheat Gluten",
            "intended_recovery_pathway": "Human Consumption",
            "eligibility_confirmed": 1,
            "status": "Partially Reserved",
            "address": "South Campus Avenue",
            "city": "Bengaluru",
            "latitude": 12.9352,
            "longitude": 77.6245
        },
        # Suitable Non-Human Animal Feed
        {
            "provider_id": user_id_map["bulk_id"],
            "title": "Vegetable Peels, Greens & Rice Residuals (Clean Feed Grade)",
            "category": "suitable_non_human",
            "total_quantity": 120.0,
            "available_quantity": 120.0,
            "unit": "kg",
            "transfer_price": 3.0,
            "service_fee": 0.5,
            "pickup_deadline": two_days,
            "storage_handling_notes": "Kept in ventilated food-grade drums, non-spoiled pre-consumer trimmings.",
            "allergens": "None",
            "intended_recovery_pathway": "Animal Feed",
            "eligibility_confirmed": 1,
            "status": "Available",
            "address": "South Campus Avenue",
            "city": "Bengaluru",
            "latitude": 12.9352,
            "longitude": 77.6245
        },
        # Organic Residuals (Compost / Biogas)
        {
            "provider_id": user_id_map["restaurant_id"],
            "title": "Organic Kitchen Scraps and Coffee Grounds",
            "category": "organic_residuals",
            "total_quantity": 80.0,
            "available_quantity": 80.0,
            "unit": "kg",
            "transfer_price": 1.5,
            "service_fee": 0.2,
            "pickup_deadline": two_days,
            "storage_handling_notes": "Segregated wet organics, strictly free of plastics and glass.",
            "allergens": "None",
            "intended_recovery_pathway": "Biogas",
            "eligibility_confirmed": 1,
            "status": "Available",
            "address": "100 Feet Road, Indiranagar",
            "city": "Bengaluru",
            "latitude": 12.9784,
            "longitude": 77.6408
        },
        # Used Cooking Oil (Strictly for Biodiesel)
        {
            "provider_id": user_id_map["restaurant_id"],
            "title": "Filtered Used Cooking Oil (UCO)",
            "category": "used_cooking_oil",
            "total_quantity": 45.0,
            "available_quantity": 15.0, # 30L reserved for Driver Needed batch
            "unit": "liters",
            "transfer_price": 35.0,
            "service_fee": 2.0,
            "pickup_deadline": two_days,
            "storage_handling_notes": "Filtered into sealed 15L metal canisters, moisture-free.",
            "allergens": "None",
            "intended_recovery_pathway": "Biodiesel",
            "eligibility_confirmed": 1,
            "status": "Partially Reserved",
            "address": "100 Feet Road, Indiranagar",
            "city": "Bengaluru",
            "latitude": 12.9784,
            "longitude": 77.6408
        }
    ]

    listing_ids = []
    for l in listings:
        cursor.execute('''
            INSERT INTO food_listings 
            (provider_id, title, category, total_quantity, available_quantity, unit, transfer_price, service_fee,
             pickup_deadline, storage_handling_notes, allergens, intended_recovery_pathway, eligibility_confirmed,
             status, address, city, latitude, longitude, is_synthetic)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        ''', (l["provider_id"], l["title"], l["category"], l["total_quantity"], l["available_quantity"],
              l["unit"], l["transfer_price"], l["service_fee"], l["pickup_deadline"], l["storage_handling_notes"],
              l["allergens"], l["intended_recovery_pathway"], l["eligibility_confirmed"], l["status"],
              l["address"], l["city"], l["latitude"], l["longitude"]))
        listing_ids.append(cursor.lastrowid)

    print("Seeding sample completed & active transactions with credit ledger records...")
    # Seed 1 completed transfer for Hope Shelter
    cursor.execute('''
        INSERT INTO buyer_requests
        (listing_id, buyer_id, requested_quantity, unit_price, total_price, service_fee, status, collection_type, buyer_notes, pickup_code, delivery_code)
        VALUES (?, ?, 15.0, 25.0, 375.0, 30.0, 'Completed', 'Delivery', 'Urgent dinner distribution for community residents.', 'PK8921', 'DL7742')
    ''', (listing_ids[0], user_id_map["shelter_id"]))
    req_completed_id = cursor.lastrowid

    cursor.execute('''
        INSERT INTO deliveries
        (request_id, driver_id, estimated_distance_km, credits_awarded, pickup_confirmed_at, delivered_at, status)
        VALUES (?, ?, 4.8, 19.6, datetime('now', '-2 hours'), datetime('now', '-1 hour'), 'Completed')
    ''', (req_completed_id, user_id_map["driver_id"]))
    deliv_id = cursor.lastrowid

    cursor.execute('''
        INSERT INTO driver_credit_ledger (driver_id, delivery_id, amount, transaction_type, description)
        VALUES (?, ?, 19.6, 'EARNED', 'Completed transfer delivery #1 (4.8 km distance band)')
    ''', (user_id_map["driver_id"], deliv_id))

    # Seed 1 pending transfer awaiting driver pickup
    cursor.execute('''
        INSERT INTO buyer_requests
        (listing_id, buyer_id, requested_quantity, unit_price, total_price, service_fee, status, collection_type, buyer_notes, pickup_code, delivery_code)
        VALUES (?, ?, 30.0, 35.0, 1050.0, 60.0, 'Driver Needed', 'Delivery', 'Industrial batch pickup for certified transesterification.', 'PK4410', 'DL9912')
    ''', (listing_ids[4], user_id_map["biogas_buyer_id"]))

    # Seed 1 pending request awaiting provider approval
    cursor.execute('''
        INSERT INTO buyer_requests
        (listing_id, buyer_id, requested_quantity, unit_price, total_price, service_fee, status, collection_type, buyer_notes, pickup_code, delivery_code)
        VALUES (?, ?, 10.0, 15.0, 150.0, 15.0, 'Requested', 'Delivery', 'Evening meal support for shelter residents.', 'PK3308', 'DL6194')
    ''', (listing_ids[1], user_id_map["shelter_id"]))

    conn.commit()
    conn.close()
    print("Database seeding completed successfully with synthetic demonstration records.")

if __name__ == "__main__":
    seed_database()
