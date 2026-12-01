"""Import devices from an external inventory (NetAlertX).

Keeps imported evidence explicitly dated and attributed. Uses existing room IDs
when local and imported evidence identify the same MAC within the lab. Imported
devices are recorded under a stable 'netalertx-import' scope so they never become
newly leased router clients on their own.
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")
IMPORT_SCOPE = "netalertx-import"
MAX_AGE_HOURS = 7 * 24  # Treat exports older than 7 days as stale


class ImportResult:
    """Return value for import operations."""

    def __init__(self, valid=0, skipped=0, errors=(), timestamp=None):
        self.valid = valid
        self.skipped = skipped
        self.errors = list(errors) if errors else []
        self.timestamp = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")

    def to_dict(self):
        return {"valid": self.valid, "skipped": self.skipped, "errors": self.errors,
                "timestamp": self.timestamp, "scope": IMPORT_SCOPE}


def _normalise_mac(raw):
    """Lowercase and validate a MAC address string. Returns None on failure."""
    if raw is None:
        return None
    m = str(raw).strip().lower()
    return m if MAC.fullmatch(m) else None


def _normalise_name(raw):
    """Return a non-empty name or None."""
    if raw is None:
        return None
    n = str(raw).strip()
    return n if n else None


def validate_row(row):
    """Validate a single device record from NetAlertX export.

    Accepts dicts with any combination of keys. Required: devMAC (non-empty,
    valid hex). Helpful: devName, devIP. Returns (mac, info) tuple or None.
    """
    if not isinstance(row, dict):
        return None
    mac_raw = row.get("devMAC", row.get("devMac", row.get("mac", "")))
    mac = _normalise_mac(mac_raw)
    if not mac:
        return None
    name = _normalise_name(row.get("devName", row.get("devName", row.get("name", ""))))
    ip = _normalise_name(row.get("devIP", row.get("devIp", row.get("ip", ""))))
    info = {"mac": mac}
    if name:
        info["name"] = name
    if ip:
        try:
            import ipaddress
            info["ip"] = str(ipaddress.IPv4Address(ip))
        except ValueError:
            pass
    return mac, info


def parse_netalertx_json(raw_bytes):
    """Parse NetAlertX JSON device export into rows.

    Supports two documented formats:
      {data: [...], columns: [...]} — array-of-objects with devMAC/devName fields
      [{devName:..., devMAC:...}, ...] — bare array of objects

    Returns (valid_rows, errors, bad_count) where valid_rows is list[tuple[str, dict]].
    On format error, returns ([], [error_msg], 0).
    """
    try:
        data = json.loads(raw_bytes)
    except (json.JSONDecodeError, TypeError):
        return [], ["File is not valid JSON"], 0

    errors_out: list[str] = []
    bad_count = 0
    rows: list[tuple[str, dict]] = []

    if isinstance(data, dict):
        payload = data.get("data")
        if payload is None:
            return [], ["Missing 'data' key"], 0
        if not isinstance(payload, list):
            return [], ["Invalid 'data' value — expected an array"], 0
        for idx, item in enumerate(payload):
            result = validate_row(item)
            if result:
                rows.append(result)
            else:
                errors_out.append(_error_text(idx, item))
                bad_count += 1
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            result = validate_row(item)
            if result:
                rows.append(result)
            else:
                errors_out.append(f"Row {idx + 1}: invalid device record")
                bad_count += 1
    else:
        return [], ["Expected a JSON array or an object with a 'data' key"], 0

    return rows, errors_out, bad_count


def _error_text(idx, item):
    """Build a user-friendly error message for a skipped row."""
    if isinstance(item, dict):
        raw = item.get("devMAC", item.get("devMac", "")).strip() if isinstance(item.get("devMAC"), str) else ""
        if not raw:
            raw = item.get("mac", "").strip() if isinstance(item.get("mac"), str) else ""
        if raw:
            return f"Row {idx + 1}: invalid MAC '{raw}'"
        name = item.get("devName", item.get("name", ""))
        if name:
            return f"Row {idx + 1}: device '{name}' missing MAC address"
    return f"Row {idx + 1}: malformed record"


def process_file(path, db):
    """Read a file, parse it, and record validated rows into the database.

    The database is updated using the same schema as discovery.py (sources table,
    edges table). Each row gets a first_seen/last_seen stamped at processing time.
    Returns an ImportResult.
    """
    now_str = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        content = path.read_text(errors="replace")
    except OSError as exc:
        return ImportResult(errors=[f"Cannot read file: {exc}"])

    rows, errors, bad_count = parse_netalertx_json(content.encode())
    if not rows and errors:
        return ImportResult(skipped=bad_count, errors=errors, timestamp=now_str)

    # Record in DB
    scope = IMPORT_SCOPE
    db.execute("INSERT OR IGNORE INTO sources VALUES (?)", (scope,))
    current_count = 0
    for mac, info in rows:
        identity = mac  # MAC is the unique identity for imported devices
        facts = json.dumps(info)
        db.execute("""INSERT INTO edges VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                      ON CONFLICT(scope, identity) DO UPDATE SET
                      facts=excluded.facts, last_seen=excluded.last_seen, current=1""",
                   (scope, identity, scope, "Import", facts, now_str, now_str, 0))
        current_count += 1

    return ImportResult(valid=current_count, skipped=bad_count, errors=errors, timestamp=now_str)


def check_file_age(path):
    """Check if a NetAlertX export file is potentially stale (>7 days old).

    Returns (is_stale, age_hours). If the file cannot be stat'd, returns (False, None).
    """
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        age = (datetime.now(timezone.utc) - mtime).total_seconds() / 3600
        return age > MAX_AGE_HOURS, round(age, 1)
    except OSError:
        return False, None


def load_example():
    """Return a small example dataset suitable for offline testing.

    Clearly labelled as offline/fictional. Includes one good device, one with
    bad MAC, and one without a MAC — to demonstrate validation feedback.
    """
    return """\
{
  "columns": ["devName","devMAC","devIP","devType"],
  "data": [
    {"devName":"My Router","devMAC":"AA:BB:CC:DD:EE:01","devIP":"192.168.8.1","devType":"Router"},
    {"devName":"Bad Device","devMAC":"XXXXXX","devIP":"192.168.8.2","devType":"Unknown"},
    {"devName":"No MAC Device","devIP":"192.168.8.3","devType":"Camera"}
  ]
}
"""
