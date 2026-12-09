import math
import hashlib
import random
import string
from datetime import datetime, timezone

def hash_password(password: str) -> str:
    """Hashes a password with SHA-256 and salt for secure storage."""
    salt = "sfc_salt_2026"
    return hashlib.sha256((password + salt).encode('utf-8')).hexdigest()

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return hash_password(plain_password) == hashed_password

def calculate_haversine_distance(lat1, lon1, lat2, lon2):
    """
    Computes approximate straight-line Haversine distance in kilometers.
    Explicitly labeled as straight-line distance, avoiding fake traffic ETA.
    """
    if None in (lat1, lon1, lat2, lon2):
        return None
    try:
        lat1, lon1, lat2, lon2 = float(lat1), float(lon1), float(lat2), float(lon2)
    except (ValueError, TypeError):
        return None

    # Earth radius in kilometers
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(R * c, 2)

def generate_verification_code(length=6) -> str:
    """Generates an alphanumeric verification code for pickup/delivery verification."""
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=length))

def calculate_driver_credits(distance_km: float, base=10.0, per_km=2.0, max_credits=50.0) -> float:
    """Calculates credits transparently based on distance band rules."""
    if distance_km is None or distance_km < 0:
        return base
    credits = base + (distance_km * per_km)
    return round(min(credits, max_credits), 1)
