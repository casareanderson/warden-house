"""Read-only stdio tools for Hermes and other MCP clients."""
import json
import sqlite3
import sys

TOOLS = (
    {
        "name": "house_inventory",
        "description": (
            "Read Warden House rooms, network evidence, source status and observation times."
        ),
    },
    {
        "name": "router_additions",
        "description": (
            "Read DHCP clients first observed after the initial router baseline, newest first."
        ),
    },
    {
        "name": "events_query",
        "description": (
            "Query per-source change events (new_device, changed, disappeared). "
            "Parameters: time_window (default '24h'), scope (optional device scope)."
        ),
    },
)
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def read_latest(directory):
    uri = (directory / "history.sqlite3").resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    try:
        row = db.execute("SELECT payload FROM latest WHERE id=1").fetchone()
        if row is None:
            raise ValueError("Empty snapshot")
        return json.loads(row[0])
    finally:
        db.close()


def _events_from_db(directory, time_window="24h", scope=None):
    """Query events from SQLite using the same schema as discovery module."""
    uri = (directory / "history.sqlite3").resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    cutoff = f"(datetime('now') - INTERVAL '{time_window}' HOUR)"
    sql = "SELECT id, scope, identity, kind, observed_at, details, source_time, source_label FROM events WHERE observed_at > ?"
    params = [cutoff]
    if scope:
        sql += " AND scope = ?"
        params.append(scope)
    sql += " ORDER BY observed_at ASC"
    rows = db.execute(sql, params).fetchall()
    events = []
    for r in rows:
        events.append(
            {
                "id": r[0],
                "scope": r[1],
                "identity": r[2],
                "kind": r[3],
                "observed_at": r[4],
                "details": json.loads(r[5]) if r[5] else {},
                "source_time": r[6],
                "source_label": r[7],
            }
        )
    db.close()
    return events


def handle(message, directory):
    if not isinstance(message, dict) or "id" not in message:
        return None
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    method = message.get("method")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return dict(reply, error={"code": -32602, "message": "Invalid parameters"})
    if method == "initialize":
        version = params.get("protocolVersion")
        result = {
            "protocolVersion": version if version in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "warden-house", "version": "1.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {
            "tools": [
                dict(tool, inputSchema={"type": "object", "properties": {}, "additionalProperties": False})
                for tool in TOOLS
            ]
        }
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(name, str) or name not in {tool["name"] for tool in TOOLS}:
            return dict(reply, error={"code": -32602, "message": "Unknown tool or invalid arguments"})
        try:
            data = read_latest(directory)
            if name == "router_additions":
                records = [r for r in data["connections"] if r["source"] == "DHCP" and r["baseline"] is False]
                ap_connections = [r for r in data["connections"] if r["source"] == "hostapd"]
                data = {
                    "observed_at": data["observed_at"],
                    "dhcp": data["sources"]["DHCP"],
                    "wifi_aps": data["sources"].get("Wi-Fi APs", "Not configured"),
                    "additions": sorted(records, key=lambda r: r["first_seen"], reverse=True),
                    "wifi_clients": len(ap_connections),
                }
            elif name == "events_query":
                tw = args.get("time_window", "24h")
                sc = args.get("scope", None)
                evts = _events_from_db(directory, tw, sc)
                data = {
                    "observed_at": data.get("observed_at"),
                    "events": evts,
                    "count": len(evts),
                }
            result = {"content": [{"type": "text", "text": json.dumps(data)}]}
        except (sqlite3.Error, ValueError):
            result = {
                "isError": True,
                "content": [
                    {
                        "type": "text",
                        "text": "No readable snapshot. Run Warden House with this state directory.",
                    }
                ],
            }
    else:
        return dict(reply, error={"code": -32601, "message": "Unknown method"})
    return dict(reply, result=result)


def serve_stdio(directory):
    for line in sys.stdin:
        try:
            response = handle(json.loads(line), directory)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}}
        if response is not None:
            print(json.dumps(response), flush=True)
