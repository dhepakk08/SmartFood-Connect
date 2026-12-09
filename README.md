# Smart Food Connect

## Cloud-Based Big Data Analytics Platform for Surplus Food Redistribution and Circular Resource Recovery

### Academic Capstone Prototype (Demonstration System)

---

### 1. Executive Summary

**Smart Food Connect** is an end-to-end web platform designed to streamline the redistribution of surplus food and circular recovery of food residuals. The platform strictly enforces safety and segregation rules across four distinct streams:
1. **Human-Edible Prepared Food:** Subsidized surplus from restaurants and bulk messes routed strictly to verified NGOs and shelters.
2. **Suitable Non-Human Animal Feed:** Pre-consumer trimmings and surplus spent grain routed to dairy and livestock farms.
3. **Organic Food Residuals:** Kitchen scraps and segregated organics routed to composting facilities and biomethanation plants.
4. **Used Cooking Oil (UCO):** Segregated strictly for certified biodiesel processors.

---

### 2. Verified Technology Stack

- **Backend:** Python 3.14, Flask REST API, SQLite (Local transactional storage with Supabase PostgreSQL readiness).
- **Machine Learning Module (Prevention):** Scikit-Learn Random Forest Regressor & Linear Regression baseline with chronological train-test split for next-day restaurant item demand prediction.
- **Big Data Analytics Pipeline:** Multi-node aggregation pipeline with transparent execution engine labeling (PySpark DataFrame specification with high-throughput Pandas DataFrame fallback for laptop demonstration).
- **Frontend:** HTML5, CSS3 (Custom Emerald & Navy Design System), JavaScript ES6, Chart.js, Leaflet.js.
- **Reporting Engine:** ReportLab for downloadable PDF audits and CSV streams.

---

### 3. Architecture & Big Data 5Vs Mapping

- **Volume:** Prototype records spanning synthetic multi-month item sales, listings, and transaction audit trails.
- **Velocity:** Batch analytics pipeline and simulated state machine progression.
- **Variety:** Tabular SQL schemas, geospatial coordinates, and multi-feature time series.
- **Veracity:** Two-party security code verification (provider pickup code & recipient delivery code) and explicit synthetic data disclaimers.
- **Value:** Actionable preparation buffer recommendations and quantified circular recovery pathways.

---

### 4. Verified Demonstration Credentials

All accounts come pre-configured with synthetic operational history:

| Role | Email | Password | Permissions & Scope |
| :--- | :--- | :--- | :--- |
| **Administrator** | `admin@smartfood.edu` | `AdminPassword123!` | System oversight, user approvals, analytics |
| **Restaurant** | `greenleaf@restaurant.com` | `ProviderPassword123!` | Listings, demand ML forecast & retrain |
| **Bulk Provider** | `mess@university.edu` | `ProviderPassword123!` | High-volume mess surplus listings |
| **NGO / Shelter** | `hope@shelter.org` | `ShelterPassword123!` | Human-edible surplus food purchases |
| **Secondary Buyer** | `ecobio@renewables.com` | `BuyerPassword123!` | Biogas & used cooking oil recovery |
| **Delivery Driver** | `ramesh@driver.com` | `DriverPassword123!` | Deliveries, 2-factor code handoff, credits |

---

### 5. Request Workflow & Role Endpoints

- **Buyers (`ngo_shelter`, `secondary_buyer`):**
  - `POST /api/requests` — atomically reserves available quantity (`BEGIN IMMEDIATE`) and creates a `Requested` order.
  - `GET /api/buyer/requests` — returns only requests owned by the signed-in buyer, including disclosed pricing, driver status, and handoff/pickup verification codes once accepted.
  - `POST /api/requests/<id>/status` (`{"status": "Cancelled"}`) — allows cancelling a buyer's own pending/unclaimed request and restores reserved quantity once.
- **Providers (`restaurant`, `bulk_provider`):**
  - `GET /api/provider/requests` — returns requests strictly for the signed-in provider's listings.
  - `POST /api/requests/<id>/status` — accepts (`Driver Needed` for Delivery, `Ready for Pickup` for Self-Pickup), rejects (restoring reserved quantity once), or marks Self-Pickup requests `Completed`.
- **Drivers (`driver`):**
  - `GET /api/driver/available_jobs` — returns only `Driver Needed` delivery requests not yet claimed.
  - `POST /api/driver/accept_job` — atomically claims an open job and moves it to `Driver Assigned`.
  - `GET /api/driver/my_deliveries` & `GET /api/driver/credits` — active/completed assignments and credit ledger.
- **Administrators (`admin`):**
  - `GET /api/admin/requests` — read-only platform-wide request monitoring.

---

### 6. Quick Start Instructions (Local Laptop Run)

1. **Activate Environment & Dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```

2. **Initialize Schema & Synthetic Seed Data:**
   ```powershell
   $env:PYTHONPATH="."
   python backend/database/seeder.py
   ```

3. **Start Web Server:**
   ```powershell
   python backend/app.py
   ```

4. **Run Workflow Tests:**
   ```powershell
   $env:PYTHONPATH="."
   pytest -v
   ```

5. **Access Platform in Browser:**
   Open: [http://127.0.0.1:5000](http://127.0.0.1:5000)

---

### 7. Cloud Deployment Architecture

- **Web Host:** Render, Railway, or AWS Elastic Beanstalk using `gunicorn backend.app:app`.
- **Database:** Managed PostgreSQL (e.g. Supabase) with connection string configured in `DATABASE_URL`.
- **Static Assets:** CDN edge cache with HTTPS certificate.
- **Disclaimer:** All demonstrated performance metrics apply to synthetic demonstration records.
