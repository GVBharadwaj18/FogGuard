"""DynamoDB keys and item converters for table `fogmode`. design.md §7.4."""
import hashlib
import json
import math
from decimal import Decimal

CLOCK = {"pk": "CLOCK", "sk": "REPLAY"}
NETWORK = {"pk": "CLOCK", "sk": "NETWORK"}  # reports of the last 60 replay minutes, for network_delay_60m


def train_key(train_no):
    return {"pk": f"TRAIN#{train_no}", "sk": "SCHED"}


def run_key(train_no, journey_date):
    return {"pk": f"RUN#{train_no}#{journey_date}", "sk": "STATE"}


def weather_key(hour_ts):
    return {"pk": f"WEATHER#{int(hour_ts)}", "sk": "CELLS"}


def journey_key(jid):
    return {"pk": f"JOURNEY#{jid}", "sk": "META"}


def email_hash(email):
    """SNS filter value for an address: one subscription per email, whoever registers it (SNS allows only one)."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32]


def email_key(h):
    return {"pk": f"EMAIL#{h}", "sk": "SUBSCRIPTION"}


def _plain(d):
    return int(d) if d == d.to_integral_value() else float(d)


def to_item(obj):
    """Python -> DynamoDB: floats become Decimal, NaN becomes None (DynamoDB has no NaN), dict keys become strings."""
    if isinstance(obj, dict):
        return {str(k): to_item(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_item(v) for v in obj]
    if isinstance(obj, float):
        return None if math.isnan(obj) else Decimal(repr(float(obj)))  # float(): numpy floats repr as np.float64(..)
    if hasattr(obj, "item"):  # numpy scalar
        return to_item(obj.item())
    return obj


def from_item(item) -> dict:
    """DynamoDB -> Python (Decimal becomes int or float)."""
    return json.loads(json.dumps(item, default=_plain))
