import json
from datetime import datetime, timedelta
import pytest

import backend.database.db as db_mod
from backend.app import app
from backend.utils.helpers import hash_password


@pytest.fixture
def client(tmp_path, monkeypatch):
    test_db = tmp_path / "test_smart_food.db"
    monkeypatch.setattr(db_mod, "DB_FILE", test_db)
    db_mod.init_db()

    conn = db_mod.get_db_connection()
    cur = conn.cursor()

    users = [
        ("Admin User", "admin@test.edu", "Admin123!", "admin"),
        ("Provider One", "p1@test.com", "Pass123!", "restaurant"),
        ("Provider Two", "p2@test.com", "Pass123!", "bulk_provider"),
        ("NGO One", "ngo1@test.org", "Pass123!", "ngo_shelter"),
        ("NGO Two", "ngo2@test.org", "Pass123!", "ngo_shelter"),
        ("Driver One", "d1@test.com", "Pass123!", "driver"),
        ("Driver Two", "d2@test.com", "Pass123!", "driver"),
    ]
    ids = {}
    for name, email, pwd, role in users:
        cur.execute(
            "INSERT INTO users (name, email, password_hash, role, phone, is_approved) VALUES (?, ?, ?, ?, '9999999999', 1)",
            (name, email, hash_password(pwd), role),
        )
        uid = cur.lastrowid
        ids[email] = uid
        if role in ("restaurant", "bulk_provider", "ngo_shelter"):
            cur.execute(
                "INSERT INTO organizations (user_id, org_name, org_type, address, city, latitude, longitude) VALUES (?, ?, ?, 'Addr', 'Bengaluru', 12.97, 77.59)",
                (uid, f"{name} Org", role),
            )
        elif role == "driver":
            cur.execute(
                "INSERT INTO driver_profiles (user_id, vehicle_type, capacity_kg, operating_area) VALUES (?, 'Van', 100.0, 'Central')",
                (uid,),
            )

    deadline = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    # Listing 1 owned by Provider One (40 meals)
    cur.execute(
        '''
        INSERT INTO food_listings
        (provider_id, title, category, total_quantity, available_quantity, unit, transfer_price, service_fee,
         pickup_deadline, storage_handling_notes, intended_recovery_pathway, eligibility_confirmed, status, address, city, latitude, longitude)
        VALUES (?, 'Meal Pack A', 'human_edible', 40.0, 40.0, 'meals', 20.0, 2.0, ?, 'Hot pack', 'Human Consumption', 1, 'Available', 'Addr 1', 'Bengaluru', 12.97, 77.60)
        ''',
        (ids["p1@test.com"], deadline),
    )
    l1 = cur.lastrowid

    # Listing 2 owned by Provider Two (30 meals)
    cur.execute(
        '''
        INSERT INTO food_listings
        (provider_id, title, category, total_quantity, available_quantity, unit, transfer_price, service_fee,
         pickup_deadline, storage_handling_notes, intended_recovery_pathway, eligibility_confirmed, status, address, city, latitude, longitude)
        VALUES (?, 'Meal Pack B', 'human_edible', 30.0, 30.0, 'meals', 15.0, 1.0, ?, 'Warm', 'Human Consumption', 1, 'Available', 'Addr 2', 'Bengaluru', 12.95, 77.61)
        ''',
        (ids["p2@test.com"], deadline),
    )
    l2 = cur.lastrowid

    conn.commit()
    conn.close()

    app.config["TESTING"] = True
    with app.test_client() as c:
        c.user_ids = ids
        c.listing_ids = (l1, l2)
        yield c


def login_as(client, email, password="Pass123!"):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_role_and_ownership_restrictions(client):
    l1, l2 = client.listing_ids

    # Unauthenticated endpoints must reject
    assert client.get("/api/buyer/requests").status_code == 401
    assert client.get("/api/provider/requests").status_code == 401
    assert client.get("/api/admin/requests").status_code == 401
    assert client.get("/api/driver/my_deliveries").status_code == 401

    # NGO 1 creates a request on Provider 1's listing
    assert login_as(client, "ngo1@test.org").status_code == 200
    res = client.post("/api/requests", json={"listing_id": l1, "requested_quantity": 10, "collection_type": "Delivery"})
    assert res.status_code == 201
    req1_id = res.get_json()["request_id"]

    # NGO 1 cannot accept/reject its own request
    assert client.post(f"/api/requests/{req1_id}/status", json={"status": "Accepted"}).status_code == 403
    assert client.post(f"/api/requests/{req1_id}/status", json={"status": "Rejected"}).status_code == 403

    # NGO 1 cannot call provider/admin/driver endpoints
    assert client.get("/api/provider/requests").status_code == 403
    assert client.get("/api/admin/requests").status_code == 403
    assert client.get("/api/driver/available_jobs").status_code == 403

    # NGO 2 creates a request on Provider 2's listing and only sees its own requests
    assert login_as(client, "ngo2@test.org").status_code == 200
    res2 = client.post("/api/requests", json={"listing_id": l2, "requested_quantity": 5, "collection_type": "Delivery"})
    assert res2.status_code == 201
    req2_id = res2.get_json()["request_id"]

    ngo2_reqs = client.get("/api/buyer/requests").get_json()["requests"]
    assert [r["id"] for r in ngo2_reqs] == [req2_id]

    # NGO 2 cannot cancel NGO 1's request
    assert client.post(f"/api/requests/{req1_id}/status", json={"status": "Cancelled"}).status_code == 403

    # Provider 2 only sees requests for Provider 2's listings and cannot update Provider 1's request
    assert login_as(client, "p2@test.com").status_code == 200
    p2_reqs = client.get("/api/provider/requests").get_json()["requests"]
    assert [r["id"] for r in p2_reqs] == [req2_id]
    assert client.post(f"/api/requests/{req1_id}/status", json={"status": "Accepted"}).status_code == 403

    # Admin can view all requests read-only, but cannot accept/reject
    assert login_as(client, "admin@test.edu", "Admin123!").status_code == 200
    admin_reqs = client.get("/api/admin/requests").get_json()["requests"]
    assert {r["id"] for r in admin_reqs} == {req1_id, req2_id}
    assert client.post(f"/api/requests/{req1_id}/status", json={"status": "Accepted"}).status_code == 403


def test_delivery_and_self_pickup_transitions_and_driver_claiming(client):
    l1, l2 = client.listing_ids

    # Buyer creates one Delivery request and one Self-Pickup request
    login_as(client, "ngo1@test.org")
    r_deliv = client.post(
        "/api/requests",
        json={"listing_id": l1, "requested_quantity": 10, "collection_type": "Delivery", "buyer_notes": "Please pack warm"},
    ).get_json()["request_id"]
    r_self = client.post(
        "/api/requests",
        json={"listing_id": l2, "requested_quantity": 8, "collection_type": "Self-Pickup"},
    ).get_json()["request_id"]

    # Before provider approval, Driver sees 0 available jobs
    login_as(client, "d1@test.com")
    assert client.get("/api/driver/available_jobs").get_json()["available_jobs"] == []

    # Provider 1 accepts Delivery request -> moves to 'Driver Needed'
    login_as(client, "p1@test.com")
    accept_res = client.post(
        f"/api/requests/{r_deliv}/status",
        json={"status": "Accepted", "provider_notes": "Ready at back gate"},
    )
    assert accept_res.status_code == 200
    assert accept_res.get_json()["status"] == "Driver Needed"

    # Re-accepting or rejecting an already accepted request must fail
    assert client.post(f"/api/requests/{r_deliv}/status", json={"status": "Accepted"}).status_code == 400
    assert client.post(f"/api/requests/{r_deliv}/status", json={"status": "Rejected"}).status_code == 400

    # Provider 2 accepts Self-Pickup request -> moves to 'Ready for Pickup'
    login_as(client, "p2@test.com")
    self_res = client.post(f"/api/requests/{r_self}/status", json={"status": "Accepted", "provider_notes": "Counter 2"})
    assert self_res.status_code == 200
    assert self_res.get_json()["status"] == "Ready for Pickup"

    # Driver 1 sees ONLY the Delivery request ('Driver Needed'), NOT Self-Pickup ('Ready for Pickup')
    login_as(client, "d1@test.com")
    jobs = client.get("/api/driver/available_jobs").get_json()["available_jobs"]
    assert [j["request_id"] for j in jobs] == [r_deliv]

    # Driver 1 claims the job
    claim1 = client.post("/api/driver/accept_job", json={"request_id": r_deliv})
    assert claim1.status_code == 200
    deliv_id = claim1.get_json()["delivery_id"]

    # Job disappears from available_jobs and Driver 2 cannot claim the same job
    login_as(client, "d2@test.com")
    assert client.get("/api/driver/available_jobs").get_json()["available_jobs"] == []
    claim2 = client.post("/api/driver/accept_job", json={"request_id": r_deliv})
    assert claim2.status_code == 409

    # Provider 1 sees pickup_code; Buyer sees delivery_code; Driver 1 completes 2-factor handoff
    login_as(client, "p1@test.com")
    p_reqs = client.get("/api/provider/requests").get_json()["requests"]
    pickup_code = next(r["pickup_code"] for r in p_reqs if r["id"] == r_deliv)
    assert pickup_code

    login_as(client, "ngo1@test.org")
    b_reqs = client.get("/api/buyer/requests").get_json()["requests"]
    delivery_code = next(r["delivery_code"] for r in b_reqs if r["id"] == r_deliv)
    assert delivery_code

    login_as(client, "d1@test.com")
    assert client.post("/api/driver/confirm_pickup", json={"delivery_id": deliv_id, "pickup_code": pickup_code}).status_code == 200
    complete_res = client.post("/api/driver/confirm_delivery", json={"delivery_id": deliv_id, "delivery_code": delivery_code})
    assert complete_res.status_code == 200
    assert complete_res.get_json()["credits_awarded"] > 0

    # Driver credits & my_deliveries reflect completion
    credits_data = client.get("/api/driver/credits").get_json()
    assert credits_data["total_credits"] > 0
    assert len(credits_data["ledger"]) == 1

    # Provider 2 marks Self-Pickup request as Completed
    login_as(client, "p2@test.com")
    assert client.post(f"/api/requests/{r_self}/status", json={"status": "Completed"}).status_code == 200


def test_quantity_reservation_and_exact_once_restoration(client):
    l1, _ = client.listing_ids

    # NGO 1 reserves 15 of 40 -> 25 left, Partially Reserved
    login_as(client, "ngo1@test.org")
    r1 = client.post("/api/requests", json={"listing_id": l1, "requested_quantity": 15, "collection_type": "Delivery"})
    assert r1.status_code == 201
    req1_id = r1.get_json()["request_id"]
    assert r1.get_json()["remaining_quantity"] == 25.0
    assert r1.get_json()["listing_status"] == "Partially Reserved"

    # Partially reserved listing remains visible in buyer marketplace feed
    feed = client.get("/api/listings?role_filter=ngo_shelter").get_json()["listings"]
    l1_item = next(l for l in feed if l["id"] == l1)
    assert l1_item["available_quantity"] == 25.0

    # Over-reservation attempt (> 25) is rejected cleanly
    over_res = client.post("/api/requests", json={"listing_id": l1, "requested_quantity": 30, "collection_type": "Delivery"})
    assert over_res.status_code == 400

    # NGO 2 reserves the remaining 25 -> 0 left, Fully Reserved
    login_as(client, "ngo2@test.org")
    r2 = client.post("/api/requests", json={"listing_id": l1, "requested_quantity": 25, "collection_type": "Delivery"})
    assert r2.status_code == 201
    req2_id = r2.get_json()["request_id"]
    assert r2.get_json()["remaining_quantity"] == 0.0
    assert r2.get_json()["listing_status"] == "Fully Reserved"

    # Provider 1 rejects NGO 2's 25-unit request -> 25 restored, listing becomes Partially Reserved (since 15 still reserved by NGO 1)
    login_as(client, "p1@test.com")
    rej = client.post(f"/api/requests/{req2_id}/status", json={"status": "Rejected", "provider_notes": "Capacity mismatch"})
    assert rej.status_code == 200
    assert rej.get_json()["listing_available_quantity"] == 25.0
    assert rej.get_json()["listing_status"] == "Partially Reserved"

    # Rejecting the same request again MUST fail and NOT restore another 25
    rej_again = client.post(f"/api/requests/{req2_id}/status", json={"status": "Rejected"})
    assert rej_again.status_code == 400

    # NGO 1 cancels its own 15-unit request -> 40 restored, listing becomes Available
    login_as(client, "ngo1@test.org")
    cancel_res = client.post(f"/api/requests/{req1_id}/status", json={"status": "Cancelled"})
    assert cancel_res.status_code == 200
    assert cancel_res.get_json()["listing_available_quantity"] == 40.0
    assert cancel_res.get_json()["listing_status"] == "Available"

    # Cancelling again MUST fail and keep available_quantity at 40
    assert client.post(f"/api/requests/{req1_id}/status", json={"status": "Cancelled"}).status_code == 400
