import os
import json
from datetime import datetime
from functools import wraps
from flask import Flask, request, jsonify, session, send_file, render_template, make_response
from flask_cors import CORS
from pathlib import Path
import io

from backend.config import SECRET_KEY, CATEGORIES, CREDIT_BASE_PER_DELIVERY, CREDIT_PER_KM, CREDIT_MAX_PER_DELIVERY, CREDIT_REDEMPTION_MIN_THRESHOLD
from backend.database.db import get_db_connection, init_db
from backend.utils.helpers import hash_password, verify_password, calculate_haversine_distance, generate_verification_code, calculate_driver_credits
from backend.services.demand_forecaster import generate_synthetic_historical_data, train_and_evaluate_demand_models, predict_next_day_demand
from backend.services.analytics_service import AnalyticsPipeline
from backend.services.report_generator import generate_csv_report, generate_pdf_report

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_FOLDER = PROJECT_ROOT / "frontend"

app = Flask(__name__, static_folder=str(STATIC_FOLDER), static_url_path="")
app.secret_key = SECRET_KEY
CORS(app)

analytics_engine = AnalyticsPipeline()
_db_bootstrapped = False

@app.before_request
def ensure_db_ready():
    global _db_bootstrapped
    if _db_bootstrapped or app.config.get("TESTING"):
        return
    init_db()
    conn = get_db_connection()
    user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    conn.close()
    if user_count == 0:
        from backend.database.seeder import seed_database
        seed_database()
    _db_bootstrapped = True

# Authentication Decorators
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({"error": "Unauthorized: Please log in."}), 401
        return f(*args, **kwargs)
    return decorated_function

def role_required(allowed_roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                return jsonify({"error": "Unauthorized: Please log in."}), 401
            if session.get('role') not in allowed_roles:
                return jsonify({"error": f"Forbidden: Access restricted to roles: {allowed_roles}"}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def create_notification(user_id, title, message, link="#"):
    try:
        conn = get_db_connection()
        conn.execute("INSERT INTO notifications (user_id, title, message, link) VALUES (?, ?, ?, ?)",
                     (user_id, title, message, link))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Notification error: {e}")

# Frontend Page Routes
@app.route("/")
def index():
    return send_file(STATIC_FOLDER / "index.html")

@app.route("/login")
def login_page():
    return send_file(STATIC_FOLDER / "login.html")

@app.route("/register")
def register_page():
    return send_file(STATIC_FOLDER / "register.html")

@app.route("/dashboard")
def dashboard_redirect():
    role = session.get("role")
    if not role:
        return send_file(STATIC_FOLDER / "login.html")
    if role in ["restaurant", "bulk_provider"]:
        return send_file(STATIC_FOLDER / "provider" / "index.html")
    elif role in ["ngo_shelter", "secondary_buyer"]:
        return send_file(STATIC_FOLDER / "recipient" / "index.html")
    elif role == "driver":
        return send_file(STATIC_FOLDER / "driver" / "index.html")
    elif role == "admin":
        return send_file(STATIC_FOLDER / "admin" / "index.html")
    return send_file(STATIC_FOLDER / "index.html")

# ----------------- AUTHENTICATION API -----------------
@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.json or {}
    name = data.get("name", "").strip()
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")
    role = data.get("role", "").strip()
    phone = data.get("phone", "").strip()

    if not name or not email or not password or not role:
        return jsonify({"error": "Name, email, password, and role are required."}), 400

    if role not in ['restaurant', 'bulk_provider', 'ngo_shelter', 'secondary_buyer', 'driver', 'admin']:
        return jsonify({"error": "Invalid account role."}), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    existing = cursor.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing:
        conn.close()
        return jsonify({"error": "An account with this email already exists."}), 409

    # Admin accounts pre-approved; providers, buyers, drivers require admin approval workflow
    is_approved = 1 if role == 'admin' else 0
    pwd_hash = hash_password(password)

    cursor.execute('''
        INSERT INTO users (name, email, password_hash, role, phone, is_approved)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (name, email, pwd_hash, role, phone, is_approved))
    user_id = cursor.lastrowid

    # Create associated profile record
    if role in ['restaurant', 'bulk_provider', 'ngo_shelter', 'secondary_buyer']:
        org_name = data.get("org_name", name).strip()
        org_type = data.get("org_type", role).strip()
        address = data.get("address", "").strip()
        city = data.get("city", "Bengaluru").strip()
        lat = data.get("latitude", 12.9716)
        lon = data.get("longitude", 77.5946)
        capacity_desc = data.get("capacity_desc", "")
        accepted_cats = ",".join(data.get("accepted_categories", [])) if isinstance(data.get("accepted_categories"), list) else data.get("accepted_categories", "")

        cursor.execute('''
            INSERT INTO organizations (user_id, org_name, org_type, address, city, latitude, longitude, capacity_desc, accepted_categories)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, org_name, org_type, address, city, lat, lon, capacity_desc, accepted_cats))

    elif role == 'driver':
        vehicle_type = data.get("vehicle_type", "van")
        capacity_kg = float(data.get("capacity_kg", 50.0))
        operating_area = data.get("operating_area", "Central District")

        cursor.execute('''
            INSERT INTO driver_profiles (user_id, vehicle_type, capacity_kg, operating_area)
            VALUES (?, ?, ?, ?)
        ''', (user_id, vehicle_type, capacity_kg, operating_area))

    conn.commit()
    conn.close()

    create_notification(1, "New Registration Awaiting Review", f"New user {name} ({role}) registered and is awaiting administrator verification.")

    return jsonify({
        "message": "Registration submitted successfully.",
        "user_id": user_id,
        "is_approved": bool(is_approved),
        "note": "Account created. If required, your account is queued for administrator verification."
    }), 201

@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.json or {}
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")

    conn = get_db_connection()
    cursor = conn.cursor()
    user = cursor.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    conn.close()

    if not user or not verify_password(password, user["password_hash"]):
        return jsonify({"error": "Invalid email or password."}), 401

    if not user["is_active"]:
        return jsonify({"error": "Account has been suspended. Please contact platform administration."}), 403

    # Set session
    session["user_id"] = user["id"]
    session["role"] = user["role"]
    session["name"] = user["name"]
    session["is_approved"] = bool(user["is_approved"])

    return jsonify({
        "message": "Login successful.",
        "user": {
            "id": user["id"],
            "name": user["name"],
            "email": user["email"],
            "role": user["role"],
            "is_approved": bool(user["is_approved"])
        }
    })

@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Logged out successfully."})

@app.route("/api/auth/current_user", methods=["GET"])
def current_user():
    if "user_id" not in session:
        return jsonify({"authenticated": False}), 200

    conn = get_db_connection()
    user = conn.execute("SELECT id, name, email, role, phone, is_approved, is_active FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    
    org_info = None
    driver_info = None
    if user and user["role"] in ["restaurant", "bulk_provider", "ngo_shelter", "secondary_buyer"]:
        org = conn.execute("SELECT * FROM organizations WHERE user_id = ?", (user["id"],)).fetchone()
        if org:
            org_info = dict(org)
    elif user and user["role"] == "driver":
        d = conn.execute("SELECT * FROM driver_profiles WHERE user_id = ?", (user["id"],)).fetchone()
        if d:
            driver_info = dict(d)

    unread_notifications = conn.execute("SELECT COUNT(*) as cnt FROM notifications WHERE user_id = ? AND is_read = 0", (session["user_id"],)).fetchone()["cnt"]

    conn.close()

    return jsonify({
        "authenticated": True,
        "user": dict(user),
        "organization": org_info,
        "driver_profile": driver_info,
        "unread_notifications": unread_notifications
    })

# ----------------- FOOD LISTINGS API -----------------
@app.route("/api/listings", methods=["GET"])
def get_listings():
    category = request.args.get("category")
    status_param = request.args.get("status")
    role_filter = request.args.get("role_filter") # e.g. ngo_shelter, secondary_buyer
    mine = request.args.get("mine")

    if mine in ("1", "true", "yes"):
        if "user_id" not in session:
            return jsonify({"error": "Unauthorized: Please log in."}), 401

    conn = get_db_connection()
    query = '''
        SELECT fl.*, u.name as provider_name, o.org_name, o.city, o.address as provider_address
        FROM food_listings fl
        JOIN users u ON fl.provider_id = u.id
        LEFT JOIN organizations o ON fl.provider_id = o.user_id
        WHERE 1=1
    '''
    params = []

    if mine in ("1", "true", "yes"):
        query += " AND fl.provider_id = ?"
        params.append(session["user_id"])

    if status_param is None:
        query += " AND fl.status IN ('Available', 'Partially Reserved') AND fl.available_quantity > 0"
    elif status_param != 'all':
        query += " AND fl.status = ?"
        params.append(status_param)

    if category:
        query += " AND fl.category = ?"
        params.append(category)

    # Enforce role eligibility separation
    if role_filter == 'ngo_shelter':
        # NGOs only view human-edible food
        query += " AND fl.category = 'human_edible'"
    elif role_filter == 'secondary_buyer':
        # Secondary buyers view only non-human streams
        query += " AND fl.category IN ('suitable_non_human', 'organic_residuals', 'used_cooking_oil')"

    query += " ORDER BY fl.created_at DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()

    return jsonify({"listings": [dict(r) for r in rows]})

@app.route("/api/listings", methods=["POST"])
@login_required
@role_required(["restaurant", "bulk_provider"])
def create_listing():
    data = request.json or {}
    title = data.get("title", "").strip()
    category = data.get("category", "").strip()
    quantity = float(data.get("quantity", 0.0))
    unit = data.get("unit", "kg").strip()
    transfer_price = float(data.get("transfer_price", 0.0))
    service_fee = float(data.get("service_fee", 0.0))
    deadline = data.get("pickup_deadline", "")
    storage_notes = data.get("storage_handling_notes", "").strip()
    allergens = data.get("allergens", "").strip()
    intended_pathway = data.get("intended_recovery_pathway", "Human Consumption").strip()
    eligibility_confirmed = int(data.get("eligibility_confirmed", 0))

    if not title or not category or quantity <= 0 or not deadline:
        return jsonify({"error": "Title, category, valid positive quantity, and pickup deadline are required."}), 400

    if category not in CATEGORIES:
        return jsonify({"error": f"Invalid category. Must be one of: {list(CATEGORIES.keys())}"}), 400

    # Human-edible requires explicit eligibility and safety confirmation
    if category == 'human_edible' and not eligibility_confirmed:
        return jsonify({"error": "Human-edible prepared food listings require provider confirmation of handling, hygiene, and time-temperature compliance."}), 400

    # Segregation check for used cooking oil
    if category == 'used_cooking_oil' and intended_pathway != 'Biodiesel':
        return jsonify({"error": "Used cooking oil must be dedicated solely to Biodiesel recovery."}), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    # Get provider location
    org = cursor.execute("SELECT address, city, latitude, longitude FROM organizations WHERE user_id = ?", (session["user_id"],)).fetchone()
    address = org["address"] if org else ""
    city = org["city"] if org else "Bengaluru"
    lat = org["latitude"] if org else 12.9716
    lon = org["longitude"] if org else 77.5946

    cursor.execute('''
        INSERT INTO food_listings 
        (provider_id, title, category, total_quantity, available_quantity, unit, transfer_price, service_fee,
         pickup_deadline, storage_handling_notes, allergens, intended_recovery_pathway, eligibility_confirmed,
         status, address, city, latitude, longitude, is_synthetic)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Available', ?, ?, ?, ?, 1)
    ''', (session["user_id"], title, category, quantity, quantity, unit, transfer_price, service_fee,
          deadline, storage_notes, allergens, intended_pathway, eligibility_confirmed,
          address, city, lat, lon))

    listing_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return jsonify({
        "message": "Listing published successfully.",
        "listing_id": listing_id
    }), 201

# ----------------- BUYER REQUESTS & WORKFLOW API -----------------
@app.route("/api/buyer/requests", methods=["GET"])
@login_required
@role_required(["ngo_shelter", "secondary_buyer"])
def get_buyer_requests():
    status_filter = request.args.get("status")
    conn = get_db_connection()
    query = '''
        SELECT br.id, br.listing_id, br.buyer_id, br.requested_quantity, br.unit_price,
               br.total_price, br.service_fee, br.status, br.collection_type,
               br.buyer_notes, br.provider_notes, br.pickup_code, br.delivery_code,
               br.created_at, br.updated_at,
               fl.title as listing_title, fl.category, fl.unit, fl.intended_recovery_pathway,
               fl.pickup_deadline, fl.address as pickup_address, fl.city as pickup_city,
               pu.name as provider_name, po.org_name as provider_org_name,
               po.pickup_instructions, pu.phone as provider_phone,
               d.id as delivery_id, d.status as delivery_status, d.estimated_distance_km,
               du.name as driver_name, du.phone as driver_phone
        FROM buyer_requests br
        JOIN food_listings fl ON br.listing_id = fl.id
        JOIN users pu ON fl.provider_id = pu.id
        LEFT JOIN organizations po ON fl.provider_id = po.user_id
        LEFT JOIN deliveries d ON br.id = d.request_id
        LEFT JOIN users du ON d.driver_id = du.id
        WHERE br.buyer_id = ?
    '''
    params = [session["user_id"]]
    if status_filter and status_filter != "all":
        query += " AND br.status = ?"
        params.append(status_filter)
    query += " ORDER BY br.created_at DESC, br.id DESC"

    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for r in rows:
        item = dict(r)
        item["disclosed_total"] = round(float(item["total_price"]) + float(item["service_fee"]), 2)
        # Only reveal handoff / pickup codes once provider has accepted the request
        if item["status"] not in ("Driver Needed", "Driver Assigned", "Ready for Pickup", "Picked Up", "Delivered", "Completed"):
            item["delivery_code"] = None
            item["pickup_code"] = None
        elif item["collection_type"] != "Self-Pickup":
            # For driver deliveries, pickup code belongs to provider & driver, not buyer
            item["pickup_code"] = None
        results.append(item)

    return jsonify({"requests": results})

@app.route("/api/provider/requests", methods=["GET"])
@login_required
@role_required(["restaurant", "bulk_provider"])
def get_provider_requests():
    status_filter = request.args.get("status")
    conn = get_db_connection()
    query = '''
        SELECT br.id, br.listing_id, br.buyer_id, br.requested_quantity, br.unit_price,
               br.total_price, br.service_fee, br.status, br.collection_type,
               br.buyer_notes, br.provider_notes, br.pickup_code,
               br.created_at, br.updated_at,
               fl.title as listing_title, fl.category, fl.unit, fl.intended_recovery_pathway,
               fl.available_quantity as listing_available_quantity,
               fl.total_quantity as listing_total_quantity,
               fl.status as listing_status, fl.pickup_deadline,
               bu.name as buyer_name, bu.role as buyer_role, bu.phone as buyer_phone,
               bo.org_name as buyer_org_name, bo.city as buyer_city, bo.address as buyer_address,
               d.id as delivery_id, d.status as delivery_status, d.estimated_distance_km,
               du.name as driver_name, du.phone as driver_phone
        FROM buyer_requests br
        JOIN food_listings fl ON br.listing_id = fl.id
        JOIN users bu ON br.buyer_id = bu.id
        LEFT JOIN organizations bo ON br.buyer_id = bo.user_id
        LEFT JOIN deliveries d ON br.id = d.request_id
        LEFT JOIN users du ON d.driver_id = du.id
        WHERE fl.provider_id = ?
    '''
    params = [session["user_id"]]
    if status_filter and status_filter != "all":
        query += " AND br.status = ?"
        params.append(status_filter)
    query += " ORDER BY br.created_at DESC, br.id DESC"

    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for r in rows:
        item = dict(r)
        item["disclosed_total"] = round(float(item["total_price"]) + float(item["service_fee"]), 2)
        if item["status"] not in ("Driver Needed", "Driver Assigned", "Ready for Pickup", "Picked Up", "Delivered", "Completed"):
            item["pickup_code"] = None
        results.append(item)

    return jsonify({"requests": results})

@app.route("/api/admin/requests", methods=["GET"])
@login_required
@role_required(["admin"])
def admin_get_requests():
    status_filter = request.args.get("status")
    conn = get_db_connection()
    query = '''
        SELECT br.id, br.listing_id, br.buyer_id, br.requested_quantity, br.unit_price,
               br.total_price, br.service_fee, br.status, br.collection_type,
               br.buyer_notes, br.provider_notes, br.created_at, br.updated_at,
               fl.title as listing_title, fl.category, fl.unit, fl.provider_id,
               pu.name as provider_name, po.org_name as provider_org_name,
               bu.name as buyer_name, bo.org_name as buyer_org_name,
               d.id as delivery_id, d.status as delivery_status, du.name as driver_name
        FROM buyer_requests br
        JOIN food_listings fl ON br.listing_id = fl.id
        JOIN users pu ON fl.provider_id = pu.id
        LEFT JOIN organizations po ON fl.provider_id = po.user_id
        JOIN users bu ON br.buyer_id = bu.id
        LEFT JOIN organizations bo ON br.buyer_id = bo.user_id
        LEFT JOIN deliveries d ON br.id = d.request_id
        LEFT JOIN users du ON d.driver_id = du.id
        WHERE 1=1
    '''
    params = []
    if status_filter and status_filter != "all":
        query += " AND br.status = ?"
        params.append(status_filter)
    query += " ORDER BY br.created_at DESC, br.id DESC"

    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for r in rows:
        item = dict(r)
        item["disclosed_total"] = round(float(item["total_price"]) + float(item["service_fee"]), 2)
        results.append(item)

    return jsonify({"requests": results})

@app.route("/api/requests", methods=["POST"])
@login_required
@role_required(["ngo_shelter", "secondary_buyer"])
def create_request():
    data = request.json or {}
    try:
        listing_id = int(data.get("listing_id", 0))
        requested_qty = float(data.get("requested_quantity", 0.0))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid listing ID or requested quantity."}), 400

    collection_type = (data.get("collection_type") or "Delivery").strip()
    buyer_notes = (data.get("buyer_notes") or "").strip()

    if listing_id <= 0 or requested_qty <= 0:
        return jsonify({"error": "Valid listing ID and positive requested quantity are required."}), 400

    if collection_type not in ("Delivery", "Self-Pickup"):
        return jsonify({"error": "Collection type must be 'Delivery' or 'Self-Pickup'."}), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("BEGIN IMMEDIATE")
        listing = cursor.execute("SELECT * FROM food_listings WHERE id = ?", (listing_id,)).fetchone()
        if not listing:
            conn.rollback()
            return jsonify({"error": "Listing not found."}), 404

        if listing["status"] not in ['Available', 'Partially Reserved'] or float(listing["available_quantity"]) <= 0:
            conn.rollback()
            return jsonify({"error": f"Listing is no longer available (Status: {listing['status']})."}), 400

        # Eligibility verification: NGO cannot buy non-edible; Secondary buyer cannot buy human-edible
        buyer_role = session["role"]
        if buyer_role == 'ngo_shelter' and listing['category'] != 'human_edible':
            conn.rollback()
            return jsonify({"error": "NGOs and shelters may only request human-edible surplus food."}), 403

        if buyer_role == 'secondary_buyer' and listing['category'] == 'human_edible':
            conn.rollback()
            return jsonify({"error": "Secondary recovery buyers cannot claim human-edible food meant for shelters."}), 403

        # Secondary buyer check for category acceptance
        if buyer_role == 'secondary_buyer':
            org = cursor.execute("SELECT accepted_categories FROM organizations WHERE user_id = ?", (session["user_id"],)).fetchone()
            accepted = [c.strip() for c in ((org["accepted_categories"] if org else "") or "").split(",") if c.strip()]
            if accepted and listing["category"] not in accepted:
                conn.rollback()
                return jsonify({"error": f"Your buyer profile is not certified for category '{listing['category']}'."}), 403

        # Check available quantity strictly
        available_qty = float(listing["available_quantity"])
        if requested_qty > available_qty + 1e-6:
            conn.rollback()
            return jsonify({"error": f"Requested quantity ({requested_qty}) exceeds available amount ({available_qty})."}), 400

        # Reserve quantity atomically
        new_avail = round(available_qty - requested_qty, 4)
        if new_avail < 1e-6:
            new_avail = 0.0
        new_status = 'Fully Reserved' if new_avail == 0 else 'Partially Reserved'
        cursor.execute(
            "UPDATE food_listings SET available_quantity = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_avail, new_status, listing_id)
        )

        unit_price = float(listing["transfer_price"])
        total_price = round(requested_qty * unit_price, 2)
        service_fee = round(requested_qty * float(listing["service_fee"]), 2)
        pickup_code = generate_verification_code()
        delivery_code = generate_verification_code()

        cursor.execute('''
            INSERT INTO buyer_requests
            (listing_id, buyer_id, requested_quantity, unit_price, total_price, service_fee, status, collection_type, buyer_notes, pickup_code, delivery_code)
            VALUES (?, ?, ?, ?, ?, ?, 'Requested', ?, ?, ?, ?)
        ''', (listing_id, session["user_id"], requested_qty, unit_price, total_price, service_fee, collection_type, buyer_notes, pickup_code, delivery_code))
        request_id = cursor.lastrowid

        cursor.execute(
            "INSERT INTO audit_events (user_id, action, details) VALUES (?, ?, ?)",
            (session["user_id"], "REQUEST_CREATED", f"Request #{request_id} created for listing #{listing_id} ({requested_qty} {listing['unit']}).")
        )

        conn.commit()

        # Send notification to provider
        create_notification(listing["provider_id"], "New Surplus Request Received", f"A recipient requested {requested_qty} {listing['unit']} of '{listing['title']}'.")

        return jsonify({
            "message": "Request submitted and quantity successfully reserved.",
            "request_id": request_id,
            "status": "Requested",
            "collection_type": collection_type,
            "total_price": total_price,
            "service_fee": service_fee,
            "disclosed_total": round(total_price + service_fee, 2),
            "remaining_quantity": new_avail,
            "listing_status": new_status
        }), 201

    except Exception as e:
        conn.rollback()
        return jsonify({"error": f"Transaction failed: {str(e)}"}), 500
    finally:
        conn.close()

@app.route("/api/requests/<int:request_id>/status", methods=["POST"])
@login_required
def update_request_status(request_id):
    data = request.json or {}
    new_status = (data.get("status") or "").strip()
    provider_notes = (data.get("provider_notes") or "").strip()

    valid_actions = ['Accepted', 'Rejected', 'Completed', 'Cancelled']
    if new_status not in valid_actions:
        return jsonify({"error": f"Invalid status action. Allowed actions: {valid_actions}"}), 400

    user_id = session["user_id"]
    role = session.get("role")

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("BEGIN IMMEDIATE")
        req = cursor.execute('''
            SELECT br.*, fl.provider_id, fl.total_quantity, fl.available_quantity,
                   fl.status as listing_status, fl.title as listing_title, fl.unit as listing_unit,
                   fl.id as listing_id
            FROM buyer_requests br
            JOIN food_listings fl ON br.listing_id = fl.id
            WHERE br.id = ?
        ''', (request_id,)).fetchone()

        if not req:
            conn.rollback()
            return jsonify({"error": "Request not found."}), 404

        current_status = req["status"]

        # Strict server-side role & ownership authorization
        if role in ('restaurant', 'bulk_provider'):
            if req["provider_id"] != user_id:
                conn.rollback()
                return jsonify({"error": "Forbidden: You can only manage requests for your own listings."}), 403
        elif role in ('ngo_shelter', 'secondary_buyer'):
            if req["buyer_id"] != user_id:
                conn.rollback()
                return jsonify({"error": "Forbidden: You can only manage your own requests."}), 403
            if new_status != 'Cancelled':
                conn.rollback()
                return jsonify({"error": "Forbidden: Only the listing provider can accept, reject, or complete requests."}), 403
        else:
            conn.rollback()
            return jsonify({"error": "Forbidden: Only the listing provider can accept or reject requests."}), 403

        # Validate permitted state machine transitions
        if new_status == 'Accepted':
            if current_status != 'Requested':
                conn.rollback()
                return jsonify({"error": f"Cannot accept request in status '{current_status}'. Only 'Requested' requests can be accepted."}), 400
            final_status = 'Driver Needed' if req['collection_type'] == 'Delivery' else 'Ready for Pickup'
            cursor.execute(
                "UPDATE buyer_requests SET status = ?, provider_notes = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (final_status, provider_notes, request_id)
            )
            cursor.execute(
                "INSERT INTO audit_events (user_id, action, details) VALUES (?, ?, ?)",
                (user_id, "REQUEST_ACCEPTED", f"Request #{request_id} accepted -> {final_status}.")
            )
            conn.commit()
            create_notification(req["buyer_id"], "Request Accepted", f"Your food request #{request_id} was accepted ({final_status}).")
            return jsonify({
                "message": f"Request accepted and moved to '{final_status}'.",
                "status": final_status,
                "request_id": request_id
            })

        elif new_status in ('Rejected', 'Cancelled'):
            # Prevent double restoration and prevent cancelling after driver assignment/pickup/completion
            cancellable_statuses = ('Requested', 'Ready for Pickup', 'Driver Needed')
            if new_status == 'Rejected' and current_status != 'Requested':
                conn.rollback()
                return jsonify({"error": f"Cannot reject request in status '{current_status}'. Only 'Requested' requests can be rejected."}), 400
            if new_status == 'Cancelled' and current_status not in cancellable_statuses:
                conn.rollback()
                return jsonify({"error": f"Cannot cancel request in status '{current_status}'."}), 400

            # Restore reserved quantity exactly once
            total_qty = float(req["total_quantity"])
            restored_avail = min(total_qty, round(float(req["available_quantity"]) + float(req["requested_quantity"]), 4))
            if abs(total_qty - restored_avail) < 1e-6:
                restored_avail = total_qty

            if req["listing_status"] in ('Available', 'Partially Reserved', 'Fully Reserved'):
                if restored_avail >= total_qty:
                    new_listing_status = 'Available'
                elif restored_avail > 0:
                    new_listing_status = 'Partially Reserved'
                else:
                    new_listing_status = 'Fully Reserved'
            else:
                new_listing_status = req["listing_status"]

            cursor.execute(
                "UPDATE food_listings SET available_quantity = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (restored_avail, new_listing_status, req["listing_id"])
            )

            notes_to_save = provider_notes if role in ('restaurant', 'bulk_provider') else (req["provider_notes"] or "")
            cursor.execute(
                "UPDATE buyer_requests SET status = ?, provider_notes = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_status, notes_to_save, request_id)
            )
            cursor.execute(
                "INSERT INTO audit_events (user_id, action, details) VALUES (?, ?, ?)",
                (user_id, f"REQUEST_{new_status.upper()}", f"Request #{request_id} {new_status.lower()}; restored {req['requested_quantity']} to listing #{req['listing_id']}.")
            )
            conn.commit()

            if role in ('restaurant', 'bulk_provider'):
                create_notification(req["buyer_id"], f"Request {new_status}", f"Your food request #{request_id} was {new_status.lower()} by the provider.")
            else:
                create_notification(req["provider_id"], "Request Cancelled", f"Buyer cancelled request #{request_id}; quantity has been restored.")

            return jsonify({
                "message": f"Request status updated to '{new_status}' and reserved quantity restored.",
                "status": new_status,
                "request_id": request_id,
                "listing_available_quantity": restored_avail,
                "listing_status": new_listing_status
            })

        elif new_status == 'Completed':
            if current_status != 'Ready for Pickup' or req['collection_type'] != 'Self-Pickup':
                conn.rollback()
                return jsonify({"error": "Only 'Ready for Pickup' Self-Pickup requests can be marked Completed by the provider."}), 400
            notes_to_save = provider_notes if provider_notes else (req["provider_notes"] or "")
            cursor.execute(
                "UPDATE buyer_requests SET status = 'Completed', provider_notes = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (notes_to_save, request_id)
            )
            cursor.execute(
                "INSERT INTO audit_events (user_id, action, details) VALUES (?, ?, ?)",
                (user_id, "SELF_PICKUP_COMPLETED", f"Self-Pickup request #{request_id} marked Completed by provider.")
            )
            conn.commit()
            create_notification(req["buyer_id"], "Self-Pickup Completed", f"Your self-pickup request #{request_id} has been marked completed.")
            return jsonify({
                "message": "Self-pickup request marked as Completed.",
                "status": "Completed",
                "request_id": request_id
            })

    except Exception as e:
        conn.rollback()
        return jsonify({"error": f"Failed to update request status: {str(e)}"}), 500
    finally:
        conn.close()

# ----------------- DRIVER ASSIGNMENT & DELIVERIES API -----------------
@app.route("/api/driver/available_jobs", methods=["GET"])
@login_required
@role_required(["driver", "admin"])
def get_available_jobs():
    conn = get_db_connection()
    # Jobs that strictly need a driver (accepted by provider as Delivery and not yet claimed)
    query = '''
        SELECT br.id as request_id, br.requested_quantity, br.collection_type, br.created_at,
               fl.id as listing_id, fl.title, fl.category, fl.unit, fl.storage_handling_notes,
               fl.address as pickup_address, fl.latitude as pickup_lat, fl.longitude as pickup_lon,
               po.org_name as provider_name,
               buyer_org.org_name as buyer_name, buyer_org.address as dropoff_address,
               buyer_org.latitude as dropoff_lat, buyer_org.longitude as dropoff_lon
        FROM buyer_requests br
        JOIN food_listings fl ON br.listing_id = fl.id
        LEFT JOIN organizations po ON fl.provider_id = po.user_id
        JOIN organizations buyer_org ON br.buyer_id = buyer_org.user_id
        WHERE br.status = 'Driver Needed'
          AND br.collection_type = 'Delivery'
          AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.request_id = br.id)
        ORDER BY br.created_at DESC, br.id DESC
    '''
    rows = conn.execute(query).fetchall()
    conn.close()

    jobs = []
    for r in rows:
        dist_km = calculate_haversine_distance(r["pickup_lat"], r["pickup_lon"], r["dropoff_lat"], r["dropoff_lon"]) or 5.0
        credits = calculate_driver_credits(dist_km, CREDIT_BASE_PER_DELIVERY, CREDIT_PER_KM, CREDIT_MAX_PER_DELIVERY)
        job = dict(r)
        job["estimated_distance_km"] = dist_km
        job["potential_credits"] = credits
        job["distance_type"] = "Straight-line Haversine approximation"
        jobs.append(job)

    return jsonify({"available_jobs": jobs})

@app.route("/api/driver/my_deliveries", methods=["GET"])
@login_required
@role_required(["driver"])
def get_driver_deliveries():
    conn = get_db_connection()
    rows = conn.execute('''
        SELECT d.id as delivery_id, d.request_id, d.estimated_distance_km, d.credits_awarded,
               d.pickup_confirmed_at, d.delivered_at, d.status as delivery_status, d.created_at,
               br.status as request_status, br.requested_quantity,
               fl.title, fl.category, fl.unit, fl.address as pickup_address, fl.storage_handling_notes,
               po.org_name as provider_org_name, pu.name as provider_name, pu.phone as provider_phone,
               bo.org_name as buyer_org_name, bo.address as dropoff_address, bu.name as buyer_name, bu.phone as buyer_phone
        FROM deliveries d
        JOIN buyer_requests br ON d.request_id = br.id
        JOIN food_listings fl ON br.listing_id = fl.id
        JOIN users pu ON fl.provider_id = pu.id
        LEFT JOIN organizations po ON fl.provider_id = po.user_id
        JOIN users bu ON br.buyer_id = bu.id
        LEFT JOIN organizations bo ON br.buyer_id = bo.user_id
        WHERE d.driver_id = ?
        ORDER BY d.created_at DESC, d.id DESC
    ''', (session["user_id"],)).fetchall()
    conn.close()
    return jsonify({"deliveries": [dict(r) for r in rows]})

@app.route("/api/driver/credits", methods=["GET"])
@login_required
@role_required(["driver"])
def get_driver_credits():
    conn = get_db_connection()
    profile = conn.execute("SELECT total_credits FROM driver_profiles WHERE user_id = ?", (session["user_id"],)).fetchone()
    ledger = conn.execute('''
        SELECT id, delivery_id, amount, transaction_type, description, created_at
        FROM driver_credit_ledger
        WHERE driver_id = ?
        ORDER BY created_at DESC, id DESC
    ''', (session["user_id"],)).fetchall()
    conn.close()
    return jsonify({
        "total_credits": float(profile["total_credits"]) if profile else 0.0,
        "redemption_threshold": CREDIT_REDEMPTION_MIN_THRESHOLD,
        "ledger": [dict(l) for l in ledger]
    })

@app.route("/api/driver/accept_job", methods=["POST"])
@login_required
@role_required(["driver"])
def accept_delivery_job():
    data = request.json or {}
    try:
        request_id = int(data.get("request_id", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid request_id."}), 400

    if request_id <= 0:
        return jsonify({"error": "Valid request_id is required."}), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("BEGIN IMMEDIATE")
        req = cursor.execute('''
            SELECT br.*, fl.provider_id, fl.latitude as p_lat, fl.longitude as p_lon,
                   bo.latitude as d_lat, bo.longitude as d_lon
            FROM buyer_requests br
            JOIN food_listings fl ON br.listing_id = fl.id
            LEFT JOIN organizations bo ON br.buyer_id = bo.user_id
            WHERE br.id = ?
        ''', (request_id,)).fetchone()

        if not req:
            conn.rollback()
            return jsonify({"error": "Job request not found."}), 404

        if req["status"] != 'Driver Needed' or req["collection_type"] != 'Delivery':
            conn.rollback()
            return jsonify({"error": "Job is no longer available."}), 409

        existing_delivery = cursor.execute("SELECT id FROM deliveries WHERE request_id = ?", (request_id,)).fetchone()
        if existing_delivery:
            conn.rollback()
            return jsonify({"error": "Job has already been claimed by a driver."}), 409

        dist_km = calculate_haversine_distance(req["p_lat"], req["p_lon"], req["d_lat"], req["d_lon"]) or 5.0
        potential_credits = calculate_driver_credits(dist_km, CREDIT_BASE_PER_DELIVERY, CREDIT_PER_KM, CREDIT_MAX_PER_DELIVERY)

        cursor.execute('''
            INSERT INTO deliveries (request_id, driver_id, estimated_distance_km, credits_awarded, status)
            VALUES (?, ?, ?, ?, 'Assigned')
        ''', (request_id, session["user_id"], dist_km, potential_credits))
        delivery_id = cursor.lastrowid

        cursor.execute("UPDATE buyer_requests SET status = 'Driver Assigned', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (request_id,))

        cursor.execute('''
            INSERT INTO delivery_events (delivery_id, event_type, event_notes)
            VALUES (?, 'ASSIGNED', 'Driver accepted delivery assignment.')
        ''', (delivery_id,))

        conn.commit()

        create_notification(req["buyer_id"], "Driver Assigned", f"A driver has been assigned to delivery #{delivery_id}.")
        create_notification(req["provider_id"], "Driver Assigned", f"A driver accepted pickup for request #{request_id} (Delivery #{delivery_id}).")
        return jsonify({
            "message": "Job accepted successfully.",
            "delivery_id": delivery_id,
            "request_id": request_id,
            "status": "Driver Assigned"
        })
    except Exception as e:
        conn.rollback()
        return jsonify({"error": f"Could not accept job: {str(e)}"}), 500
    finally:
        conn.close()

@app.route("/api/driver/confirm_pickup", methods=["POST"])
@login_required
@role_required(["driver"])
def confirm_pickup():
    data = request.json or {}
    delivery_id = int(data.get("delivery_id", 0))
    code_entered = data.get("pickup_code", "").strip().upper()

    conn = get_db_connection()
    cursor = conn.cursor()

    deliv = cursor.execute('''
        SELECT d.*, br.pickup_code, br.id as req_id, br.buyer_id
        FROM deliveries d
        JOIN buyer_requests br ON d.request_id = br.id
        WHERE d.id = ? AND d.driver_id = ?
    ''', (delivery_id, session["user_id"])).fetchone()

    if not deliv:
        conn.close()
        return jsonify({"error": "Delivery assignment not found."}), 404

    if deliv["status"] != 'Assigned':
        conn.close()
        return jsonify({"error": f"Cannot confirm pickup. Current delivery status: {deliv['status']}."}), 400

    # Verification Code Check
    if code_entered != deliv["pickup_code"]:
        conn.close()
        return jsonify({"error": "Invalid pickup verification code provided by provider."}), 400

    now_iso = datetime.now().isoformat()
    cursor.execute("UPDATE deliveries SET status = 'In Transit', pickup_confirmed_at = ? WHERE id = ?", (now_iso, delivery_id))
    cursor.execute("UPDATE buyer_requests SET status = 'Picked Up' WHERE id = ?", (deliv["req_id"],))
    cursor.execute("INSERT INTO delivery_events (delivery_id, event_type, event_notes) VALUES (?, 'PICKED_UP', 'Verified pickup via security code.')", (delivery_id,))

    conn.commit()
    conn.close()

    create_notification(deliv["buyer_id"], "Surplus Picked Up", "Driver has verified pickup and is en route.")
    return jsonify({"message": "Pickup verified. Food package is in transit."})

@app.route("/api/driver/confirm_delivery", methods=["POST"])
@login_required
@role_required(["driver"])
def confirm_delivery():
    data = request.json or {}
    delivery_id = int(data.get("delivery_id", 0))
    code_entered = data.get("delivery_code", "").strip().upper()

    conn = get_db_connection()
    cursor = conn.cursor()

    deliv = cursor.execute('''
        SELECT d.*, br.delivery_code, br.id as req_id, br.buyer_id, br.listing_id, br.requested_quantity
        FROM deliveries d
        JOIN buyer_requests br ON d.request_id = br.id
        WHERE d.id = ? AND d.driver_id = ?
    ''', (delivery_id, session["user_id"])).fetchone()

    if not deliv:
        conn.close()
        return jsonify({"error": "Delivery assignment not found."}), 404

    if deliv["status"] != 'In Transit':
        conn.close()
        return jsonify({"error": "Delivery must be in transit before confirming handoff."}), 400

    if code_entered != deliv["delivery_code"]:
        conn.close()
        return jsonify({"error": "Invalid recipient delivery handoff code."}), 400

    now_iso = datetime.now().isoformat()
    credits_earned = float(deliv["credits_awarded"])

    # Complete delivery & request
    cursor.execute("UPDATE deliveries SET status = 'Completed', delivered_at = ? WHERE id = ?", (now_iso, delivery_id))
    cursor.execute("UPDATE buyer_requests SET status = 'Completed' WHERE id = ?", (deliv["req_id"],))
    cursor.execute("INSERT INTO delivery_events (delivery_id, event_type, event_notes) VALUES (?, 'COMPLETED', 'Recipient verified handoff.')", (delivery_id,))

    # Post credits to driver credit ledger
    cursor.execute('''
        INSERT INTO driver_credit_ledger (driver_id, delivery_id, amount, transaction_type, description)
        VALUES (?, ?, ?, 'EARNED', ?)
    ''', (session["user_id"], delivery_id, credits_earned, f"Delivery #{delivery_id} completion credit award ({deliv['estimated_distance_km']} km)"))

    # Update driver total credits
    cursor.execute("UPDATE driver_profiles SET total_credits = total_credits + ? WHERE user_id = ?", (credits_earned, session["user_id"]))

    conn.commit()
    conn.close()

    create_notification(session["user_id"], "Credits Awarded!", f"You earned {credits_earned} credits for completing delivery #{delivery_id}.")
    return jsonify({
        "message": "Delivery completed and verified! Credits awarded to your ledger.",
        "credits_awarded": credits_earned
    })

# ----------------- RESTAURANT DEMAND FORECASTING API -----------------
@app.route("/api/ml/forecast", methods=["GET"])
@login_required
@role_required(["restaurant", "admin"])
def get_restaurant_forecast():
    target_date = request.args.get("date")
    buffer_pct = float(request.args.get("buffer", 15.0))
    res = predict_next_day_demand(session["user_id"], target_date, buffer_pct)
    return jsonify(res)

@app.route("/api/ml/train", methods=["POST"])
@login_required
@role_required(["restaurant", "admin"])
def train_restaurant_models():
    # Ensure synthetic sales exists for the restaurant
    generate_synthetic_historical_data(session["user_id"], days=120)
    metrics = train_and_evaluate_demand_models(session["user_id"])
    return jsonify(metrics)

@app.route("/api/ml/history", methods=["GET"])
@login_required
@role_required(["restaurant", "admin"])
def get_sales_history():
    conn = get_db_connection()
    rows = conn.execute('''
        SELECT rs.*, mi.item_name
        FROM restaurant_sales rs
        JOIN menu_items mi ON rs.item_id = mi.id
        WHERE rs.user_id = ?
        ORDER BY rs.sale_date DESC LIMIT 60
    ''', (session["user_id"],)).fetchall()
    conn.close()
    return jsonify({"history": [dict(r) for r in rows], "synthetic_notice": "Records generated for demonstration purposes."})

# ----------------- ANALYTICS & BIG DATA API -----------------
@app.route("/api/analytics/platform", methods=["GET"])
def get_platform_analytics():
    overview = analytics_engine.get_platform_overview()
    return jsonify(overview)

@app.route("/api/analytics/provider", methods=["GET"])
@login_required
def get_provider_analytics_data():
    provider_id = session["user_id"]
    res = analytics_engine.get_provider_analytics(provider_id)
    return jsonify(res)

# ----------------- NOTIFICATIONS API -----------------
@app.route("/api/notifications", methods=["GET"])
@login_required
def get_user_notifications():
    conn = get_db_connection()
    notes = conn.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 30", (session["user_id"],)).fetchall()
    conn.close()
    return jsonify({"notifications": [dict(n) for n in notes]})

@app.route("/api/notifications/mark_read", methods=["POST"])
@login_required
def mark_notifications_read():
    conn = get_db_connection()
    conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (session["user_id"],))
    conn.commit()
    conn.close()
    return jsonify({"message": "Notifications marked as read."})

# ----------------- REPORTS EXPORT API -----------------
@app.route("/api/reports/export", methods=["GET"])
@login_required
def export_report():
    report_type = request.args.get("type", "listings")
    export_format = request.args.get("format", "csv") # csv or pdf
    role = session.get("role")
    user_id = session.get("user_id")

    conn = get_db_connection()
    if report_type == "listings":
        if role in ("restaurant", "bulk_provider"):
            rows = conn.execute("SELECT id, title, category, total_quantity, available_quantity, unit, transfer_price, status, created_at FROM food_listings WHERE provider_id = ?", (user_id,)).fetchall()
        else:
            rows = conn.execute("SELECT id, title, category, total_quantity, available_quantity, unit, transfer_price, status, created_at FROM food_listings").fetchall()
        data = [dict(r) for r in rows]
        fieldnames = ["id", "title", "category", "total_quantity", "available_quantity", "unit", "transfer_price", "status", "created_at"]
        title = "Food Listings Report"
    elif report_type == "transfers":
        if role in ("ngo_shelter", "secondary_buyer"):
            rows = conn.execute('''
                SELECT br.id, fl.title, fl.category, br.requested_quantity, br.total_price, br.status, br.created_at
                FROM buyer_requests br
                JOIN food_listings fl ON br.listing_id = fl.id
                WHERE br.buyer_id = ?
            ''', (user_id,)).fetchall()
        elif role in ("restaurant", "bulk_provider"):
            rows = conn.execute('''
                SELECT br.id, fl.title, fl.category, br.requested_quantity, br.total_price, br.status, br.created_at
                FROM buyer_requests br
                JOIN food_listings fl ON br.listing_id = fl.id
                WHERE fl.provider_id = ?
            ''', (user_id,)).fetchall()
        else:
            rows = conn.execute('''
                SELECT br.id, fl.title, fl.category, br.requested_quantity, br.total_price, br.status, br.created_at
                FROM buyer_requests br
                JOIN food_listings fl ON br.listing_id = fl.id
            ''').fetchall()
        data = [dict(r) for r in rows]
        fieldnames = ["id", "title", "category", "requested_quantity", "total_price", "status", "created_at"]
        title = "Redistribution Transfers Report"
    elif report_type == "credits":
        if role == "driver":
            rows = conn.execute("SELECT id, driver_id, amount, transaction_type, description, created_at FROM driver_credit_ledger WHERE driver_id = ?", (user_id,)).fetchall()
        else:
            rows = conn.execute("SELECT id, driver_id, amount, transaction_type, description, created_at FROM driver_credit_ledger").fetchall()
        data = [dict(r) for r in rows]
        fieldnames = ["id", "driver_id", "amount", "transaction_type", "description", "created_at"]
        title = "Driver Credits Ledger Report"
    else:
        conn.close()
        return jsonify({"error": "Unsupported report type."}), 400

    conn.close()

    if export_format == "csv":
        csv_bytes = generate_csv_report(data, fieldnames, title)
        return send_file(
            io.BytesIO(csv_bytes),
            mimetype="text/csv",
            as_attachment=True,
            download_name=f"{report_type}_report_{datetime.now().strftime('%Y%m%d')}.csv"
        )
    elif export_format == "pdf":
        summary = [
            f"Total records exported: {len(data)}",
            f"Report scope: {title}",
            "Data status: Capstone prototype with verified local database & synthetic demonstration records."
        ]
        table_rows = [[r.get(f, '') for f in fieldnames] for r in data]
        pdf_bytes = generate_pdf_report(title, summary, table_rows, fieldnames)
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"{report_type}_report_{datetime.now().strftime('%Y%m%d')}.pdf"
        )

# ----------------- ADMIN API -----------------
@app.route("/api/admin/users", methods=["GET"])
@login_required
@role_required(["admin"])
def admin_get_users():
    conn = get_db_connection()
    users = conn.execute('''
        SELECT u.id, u.name, u.email, u.role, u.phone, u.is_approved, u.is_active, u.created_at,
               o.org_name, o.org_type, o.accepted_categories, d.vehicle_type, d.total_credits
        FROM users u
        LEFT JOIN organizations o ON u.id = o.user_id
        LEFT JOIN driver_profiles d ON u.id = d.user_id
        ORDER BY u.created_at DESC
    ''').fetchall()
    conn.close()
    return jsonify({"users": [dict(u) for u in users]})

@app.route("/api/admin/users/<int:user_id>/approval", methods=["POST"])
@login_required
@role_required(["admin"])
def admin_approve_user(user_id):
    data = request.json or {}
    approved = int(data.get("is_approved", 1))
    conn = get_db_connection()
    conn.execute("UPDATE users SET is_approved = ? WHERE id = ?", (approved, user_id))
    conn.commit()
    conn.close()
    create_notification(user_id, "Account Status Updated", f"Your account status was updated by the administrator (Approved: {bool(approved)}).")
    return jsonify({"message": f"User approval status updated to {bool(approved)}."})

if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=True)
