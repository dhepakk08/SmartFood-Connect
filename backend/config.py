# Smart Food Connect Configuration
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

SECRET_KEY = os.environ.get("SECRET_KEY", "smart-food-connect-prototype-secret-key-capstone-2026")
DATABASE_PATH = os.environ.get("DATABASE_PATH", str(BASE_DIR / "backend" / "database" / "smart_food.db"))

# Supabase or Postgres connection string fallback
DATABASE_URL = os.environ.get("DATABASE_URL", None)

# Driver Credit Configuration
CREDIT_BASE_PER_DELIVERY = 10.0
CREDIT_PER_KM = 2.0
CREDIT_MAX_PER_DELIVERY = 50.0
CREDIT_REDEMPTION_MIN_THRESHOLD = 50.0

# Food Categories Allowed
CATEGORIES = {
    "human_edible": {
        "id": "human_edible",
        "name": "Human-Edible Prepared Food",
        "target_roles": ["ngo_shelter"],
        "description": "Safe, edible surplus meals strictly meeting handling and safety guidelines."
    },
    "suitable_non_human": {
        "id": "suitable_non_human",
        "name": "Suitable Non-Human Food / Feed By-product",
        "target_roles": ["secondary_buyer"],
        "description": "Edible for farm animals and livestock feed."
    },
    "organic_residuals": {
        "id": "organic_residuals",
        "name": "Organic Food Residuals",
        "target_roles": ["secondary_buyer"],
        "description": "Residual organic matter intended for composting and biogas processing."
    },
    "used_cooking_oil": {
        "id": "used_cooking_oil",
        "name": "Used Cooking Oil",
        "target_roles": ["secondary_buyer"],
        "description": "Used cooking oil strictly segregated for verified biodiesel conversion."
    }
}

RECOVERY_PATHWAYS = ["Human Consumption", "Animal Feed", "Compost", "Biogas", "Biodiesel"]
