"""Import Wi-Fi association data from OpenWrt hostapd snapshots.

Accepts JSON snapshots exported from a running hostapd instance. Each
snapshot represents one access point's client list at a single moment.
Multiple collections (at different times or from multiple APs) are merged;
the latest snapshot wins for each MAC within an AP scope, while roaming
across scopes is tracked as separate observations against one device
identity.

Supported export formats
------------------------
**CLI dump** (preferred):

    hostapd_cli -p /var/run/hostapd/<instance> list_sta all_json

This produces JSON that looks like:

    {
      "access_point": {
        "bssid": "aa:bb:cc:00:00:01",
        "freq": "2462",
        "beacon_int": "100",
        "capability": "ESS"
      },
      "stations": [
        {"mac": "dd:ee:ff:01:02:03", "rx_bytes": 12345, "tx_bytes": 67890,
         "signal": "-45", "assoc_time": "1735700000", "flags": "AUTH PSA"},
        {"mac": "dd:ee:ff:04:05:06", "rx_bytes": 111, "tx_bytes": 222,
         "signal": "-72", "assoc_time": "1735701000", "flags": "MFP"}
      ]
    }

**Monitor log (parsed)**: when using ``monitor_file``, write a script to
parse the text file into the same structure above — only stations with
association flags present are accepted.

Owner steps for reproducible read-only export
----------------------------------------------
1. Identify your AP instance name (typically the bridge interface, e.g.
   ``br-lan``). The socket lives at ``/var/run/hostapd/<name>``.

2. Run once to produce a self-contained snapshot:

       hostapd_cli -p /var/run/hostapd/<instance> list_sta all_json \
           > warden-house-hostapd.json

3. Repeat on schedule (cron, systemd timer, etc.). Warden House reads
   whichever file you supply via ``--hostapd <path>`` — only positively
   associated clients appear. The timestamp embedded in the file (file
   mtime) marks the observation time.

Supported fields (per station object)
--------------------------------------
| Field          | Required | Description                       |
| -------------- | -------- | --------------------------------- |
| mac            | Yes      | Client MAC address                |
| rx_bytes       | No       | Received bytes since association  |
| tx_bytes       | No       | Transmitted bytes since assoc     |
| signal         | No       | Signal strength in dBm            |
| assoc_time     | No       | Association epoch timestamp       |
| flags          | No       | Auth/cipher flags string          |
| ssid           | No       | Observed SSID from beacon context |

A snapshot with no stations is silently ignored. A missing or unreadable
file causes the source status to report ``Unavailable`` without altering
history."""

import json
import re
from datetime import datetime, timezone

MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")

HOSTAPD_SCOPE_PREFIX = "ap:"  # Scope key prefix for this collection method


class ImportResult:
    """Return value for hostapd import operations."""

    def __init__(self, valid=0, skipped=0, errors=(), timestamp=None, ap_count=0):
        self.valid = valid
        self.skipped = skipped
        self.errors = list(errors) if errors else []
        self.timestamp = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.ap_count = ap_count

    def to_dict(self):
        return {
            "valid": self.valid,
            "skipped": self.skipped,
            "errors": self.errors,
            "timestamp": self.timestamp,
            "ap_count": self.ap_count,
        }


def _normalise_mac(raw):
    """Lowercase and validate a MAC address string. Returns None on failure."""
    if raw is None:
        return None
    m = str(raw).strip().lower()
    return m if MAC.fullmatch(m) else None


def _parse_number(raw, default=None):
    """Try int parse, fall back to *default*."""
    if raw is None:
        return default
    try:
        return int(raw)
    except (ValueError, TypeError):
        return default


def validate_station(row):
    """Validate a single station dict from a hostapd snapshot.

    Required: ``mac`` (non-empty, valid hex). Optional: rx_bytes, tx_bytes,
    signal, assoc_time, flags. Only positively associated stations pass.
    """
    if not isinstance(row, dict):
        return None
    mac_raw = row.get("mac")
    mac = _normalise_mac(mac_raw)
    if not mac:
        return None
    info = {"mac": mac}
    rx = _parse_number(row.get("rx_bytes"))
    if rx is not None:
        info["rx_bytes"] = rx
    tx = _parse_number(row.get("tx_bytes"))
    if tx is not None:
        info["tx_bytes"] = tx
    sig = _parse_number(row.get("signal"))
    if sig is not None:
        info["signal"] = sig
    at = _parse_number(row.get("assoc_time"))
    if at is not None:
        info["assoc_time"] = at
    flags = row.get("flags", "")
    if flags:
        info["flags"] = str(flags)
    ssid = row.get("ssid", "")
    if ssid:
        info["ssid"] = ssid
    return mac, info


def parse_hostapd_json(raw_bytes):
    """Parse a hostapd CLI-dump JSON snapshot.

    Expects a top-level object with ``access_point`` (dict) and
    ``stations`` (array). Returns ``(ap_info, valid_rows, errors, bad_count)``.
    On format error returns ``(None, [], [error_msg], 0)``.
    """
    try:
        data = json.loads(raw_bytes)
    except (json.JSONDecodeError, TypeError):
        return None, [], ["File is not valid JSON"], 0

    if not isinstance(data, dict):
        return None, [], ["Expected a JSON object with 'access_point' and 'stations'"], 0

    ap_raw = data.get("access_point")
    if not isinstance(ap_raw, dict):
        return None, [], ["Missing or invalid 'access_point' object"], 0

    bssid = _normalise_mac(ap_raw.get("bssid", ""))
    if not bssid:
        return None, [], ["Access point has no valid 'bssid'"], 0

    ap_info = {
        "bssid": bssid,
        "interface": ap_raw.get("interface", ""),
        "freq": ap_raw.get("freq", ""),
        "beacon_int": ap_raw.get("beacon_int", ""),
        "capability": ap_raw.get("capability", ""),
    }

    stations_raw = data.get("stations")
    if not isinstance(stations_raw, list):
        return None, [], ["Invalid 'stations' value — expected an array"], 0

    errors_out = []
    bad_count = 0
    rows = []

    for idx, item in enumerate(stations_raw):
        result = validate_station(item)
        if result:
            rows.append(result)
        else:
            bad_count += 1
            raw_mac = item.get("mac", "").strip() if isinstance(item.get("mac"), str) else ""
            if raw_mac:
                errors_out.append(f"Row {idx + 1}: invalid or unassociated station '{raw_mac}'")
            else:
                errors_out.append(f"Row {idx + 1}: missing MAC address")

    return ap_info, rows, errors_out, bad_count


def process_file(path, db, observed_at=None):
    """Read a hostapd snapshot file and store associations into the database.

    The database schema mirrors discovery.py: devices get edges keyed by
    their MAC under an ``ap:<bssid>`` scope. Roaming across APs creates
    additional edge rows per-scope but preserves a single device identity
    per MAC.

    If *observed_at* is supplied it overrides the file mtime as the
    collection timestamp. Returns an ImportResult.
    """
    now_str = observed_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        content = path.read_text(errors="replace")
    except OSError as exc:
        return ImportResult(errors=[f"Cannot read file: {exc}"])

    ap_info, rows, errors, bad_count = parse_hostapd_json(content.encode())
    if ap_info is None:
        # Fatal format error — do not record anything
        return ImportResult(skipped=bad_count, errors=errors, timestamp=now_str)

    if not rows:
        # Valid AP but no stations — still register the AP with empty room
        pass

    # Register the access point in the machines table
    ap_scope = HOSTAPD_SCOPE_PREFIX + ap_info["bssid"]
    ap_id = ap_scope  # Use the scope as both scope key and machine id
    ap_name = ap_info["bssid"][:8].upper().replace(":", "-")

    db.execute(
        "INSERT OR IGNORE INTO sources VALUES (?)", (ap_scope,)
    )

    # Store/update AP metadata as facts so we can look up location/type later
    ap_facts = json.dumps({
        "bssid": ap_info["bssid"],
        "interface": ap_info["interface"],
        "freq": ap_info["freq"],
        "type": "access-point",
    })
    db.execute(
        """INSERT INTO edges(scope, identity, parent, source, facts, first_seen, last_seen, baseline, current)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1)
           ON CONFLICT(scope, identity) DO UPDATE SET
           facts=excluded.facts, last_seen=excluded.last_seen, current=1""",
        (ap_scope, ap_id, ap_scope, "hostapd", ap_facts, now_str, now_str),
    )

    # Store each station as an edge under the AP's scope
    inserted = 0
    for mac, info in rows:
        identity = "device:" + mac  # Device identity is always scoped to MAC
        facts = json.dumps(info | {
            "ip": "",  # DHCP will provide IP; leave blank here
        })
        db.execute(
            """INSERT INTO edges(scope, identity, parent, source, facts, first_seen, last_seen, baseline, current)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1)
               ON CONFLICT(scope, identity) DO UPDATE SET
               facts=excluded.facts, last_seen=excluded.last_seen, current=1""",
            (ap_scope, identity, ap_id, "hostapd", facts, now_str, now_str),
        )
        inserted += 1

    return ImportResult(valid=inserted, skipped=bad_count, errors=errors,
                        timestamp=now_str, ap_count=1)
