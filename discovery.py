"""Read local evidence and keep a history of device relationships."""
import ipaddress
import json
import re
import socket
import subprocess
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from importer import IMPORT_SCOPE, MAX_AGE_HOURS
from hostapd_importer import HOSTAPD_SCOPE_PREFIX, parse_hostapd_json

# Pattern for valid MAC addresses — used everywhere
MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")
LEASE_FILES = (Path("/var/lib/misc/dnsmasq.leases"), Path("/tmp/dhcp.leases"),
               Path("/var/lib/dnsmasq/dnsmasq.leases"))
_prev_snapshots: dict[str, dict[str, dict]] = {}  # scope -> {mac -> {ip, name}}


def _get_prev_snapshots():
    return _prev_snapshots


def _set_prev_snapshots(val):
    global _prev_snapshots
    _prev_snapshots = val


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def gateway(routes):
    candidates = []
    for line in routes.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[1] != "00000000" or fields[7] != "00000000":
            continue
        try:
            if int(fields[3], 16) & 3 == 3:
                address = str(ipaddress.IPv4Address(bytes.fromhex(fields[2])[::-1]))
                candidates.append((int(fields[6]), address, fields[0]))
        except ValueError:
            continue
    return min(candidates)[1:] if candidates else (None, None)


def device(ip, mac, name="", interface="", expires=""):
    mac = mac.lower()
    if not MAC.fullmatch(mac) or mac in {"00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"}:
        return None
    try:
        ip = str(ipaddress.IPv4Address(ip))
    except ValueError:
        return None
    return dict(ip=ip, mac=mac, name=name, interface=interface, expires=expires)


def observations(kind, content, now, interface=None):
    for line in content.splitlines():
        f = line.split()
        if kind == "DHCP" and len(f) >= 4:
            try:
                expiry = int(f[0])
                if expiry and expiry <= now:
                    continue
                until = datetime.fromtimestamp(expiry, timezone.utc).isoformat() if expiry else "No expiry"
            except (ValueError, OSError, OverflowError):
                continue
            row = device(f[2], f[1], "" if f[3] == "*" else f[3], expires=until)
        elif kind == "ARP" and len(f) == 6 and (interface is None or f[5] == interface):
            try:
                if not (int(f[2], 16) & 2):
                    continue
            except ValueError:
                continue
            row = device(f[0], f[3], interface=f[5])
        else:
            continue
        if row:
            yield row


def init_db(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sources(scope TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS edges(scope TEXT, identity TEXT, parent TEXT, source TEXT,
            facts TEXT, first_seen TEXT, last_seen TEXT, baseline INTEGER, current INTEGER,
            PRIMARY KEY(scope,identity));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope TEXT NOT NULL, identity TEXT NOT NULL, kind TEXT NOT NULL,
            observed_at TEXT NOT NULL, details TEXT DEFAULT '{}',
            source_time TEXT, source_label TEXT);
        CREATE INDEX IF NOT EXISTS idx_events_scope_kind ON events(scope, kind);
        CREATE INDEX IF NOT EXISTS idx_events_time ON events(observed_at);
    """)


def hermes_state(path, proc, now):
    result = {"status": "Unavailable", "active": None}
    try:
        state = json.loads(path.read_text())
        value = state["updated_at"]
        updated = (datetime.fromtimestamp(value, timezone.utc) if type(value) in (int, float)
                   else datetime.fromisoformat(value.replace("Z", "+00:00")))
        age = (now - updated).total_seconds()
        pid = state["pid"]
        count = state["active_agents"]
        if type(pid) is not int or pid < 1 or type(count) is not int or count < 0:
            return result
        if state["gateway_state"] != "running" or not 0 <= age <= 300:
            return dict(result, status="Last report inactive or stale", observed_at=updated.isoformat())
        argv = (proc / str(pid) / "cmdline").read_bytes().lower().split(b"\x00")
        if any(b"hermes" in arg for arg in argv):
            return dict(status="Reporting", active=count, observed_at=updated.isoformat())
    except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        pass
    return result


def machine(identifier, name, kind, intro, nodes, shape="pc"):
    return dict(id=identifier, name=name, kind=kind, type=shape, intro=intro, nodes=nodes)


def local_services():
    try:
        result = subprocess.run(["systemctl", "list-units", "--state=running", "--type=service",
            "--no-legend", "--no-pager", "--plain"], capture_output=True, text=True,
            errors="replace", timeout=3, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    services = []
    for line in result.stdout.splitlines():
        fields = line.split(maxsplit=4)
        if len(fields) == 5 and fields[0].endswith(".service") and fields[3] == "running":
            services.append([fields[0], fields[4]])
    return sorted(services)


def collect_count(db):
    """Return total distinct devices (targets) currently tracked across all scopes."""
    row = db.execute(
        "SELECT COUNT(DISTINCT substr(identity, instr(identity, ':') + 1)) FROM edges WHERE identity LIKE 'device:%'").fetchone()
    return row[0] if row else 0


def _age_hours(iso_str, now):
    """Compute hours between an ISO timestamp and a datetime."""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return (now - dt).total_seconds() / 3600
    except (ValueError, TypeError, AttributeError):
        return 0.0


# ── Change-journal helpers ────────────────────────────────────────────────

def _insert_edge(db, scope, data, at, baseline=False, kind="DHCP"):
    """Insert/merge a single edge observation."""
    row = {k: v for k, v in data.items() if not k.startswith("_") and k != "parent"}
    if kind == "ARP":
        identity = json.dumps([data["mac"], data["ip"], data["interface"]])
    else:
        identity = data["mac"]
    db.execute("""INSERT INTO edges VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                  ON CONFLICT(scope, identity) DO UPDATE SET
                  facts=excluded.facts, last_seen=excluded.last_seen, current=1""",
               (scope, identity, data["parent"], kind,
                json.dumps(row), at, at, int(baseline)))


def _snap_from_rows(rows):
    snap = {}
    for r in rows:
        d = json.loads(r["facts"])
        snap[d["mac"]] = {"ip": d.get("ip"), "name": d.get("name")}
    return snap


def _compare_scopes(prev_snaps, curr_rows, at):
    events = []
    curr_by_scope = {}
    for r in curr_rows:
        s = r["parent"]
        curr_by_scope.setdefault(s, []).append(r)

    for scope, rows in curr_by_scope.items():
        prev = prev_snaps.get(scope, {})
        curr = _snap_from_rows(rows)

        for mac in sorted(set(curr) - set(prev)):
            d = curr[mac]
            events.append({
                "scope": scope, "identity": "device:" + mac,
                "kind": "new_device", "observed_at": at,
                "details": json.dumps({"ip": d["ip"], "name": d["name"] or "", "parent": scope}),
                "source_time": at, "source_label": rows[0]["source"]})

        for mac in sorted(set(prev) & set(curr)):
            changed = {}
            if prev[mac].get("ip") != curr[mac].get("ip"):
                changed["ip"] = {"from": prev[mac].get("ip"), "to": curr[mac].get("ip")}
            if prev[mac].get("name") != curr[mac].get("name"):
                changed["name"] = {"from": prev[mac].get("name") or "", "to": curr[mac].get("name") or ""}
            if changed:
                events.append({
                    "scope": scope, "identity": "device:" + mac,
                    "kind": "changed", "observed_at": at,
                    "details": json.dumps(changed | {"parent": scope}),
                    "source_time": at, "source_label": rows[0]["source"]})

        for mac in sorted(set(prev) - set(curr)):
            events.append({
                "scope": scope, "identity": "device:" + mac,
                "kind": "disappeared", "observed_at": at,
                "details": json.dumps({"ip": prev[mac].get("ip"), "name": prev[mac].get("name", "")}),
                "source_time": at, "source_label": "evidence"})

    return events


def record_changes(db, at, prev_snaps):
    db.row_factory = sqlite3.Row
    rows = list(db.execute("SELECT parent, source, facts FROM edges ORDER BY parent, identity"))
    events = _compare_scopes(prev_snaps, rows, at)

    counter = 0
    for ev in events:
        counter += 1
        db.execute(
            """INSERT INTO events(scope, identity, kind, observed_at, details, source_time, source_label)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (ev["scope"], ev["identity"], ev["kind"], ev["observed_at"],
             ev["details"], ev["source_time"], ev["source_label"]))

    new_snaps = {}
    for r in rows:
        s = r["parent"]
        new_snaps.setdefault(s, []).append(r)
    for s, sr in new_snaps.items():
        new_snaps[s] = _snap_from_rows(sr)
    db.row_factory = None
    return events, new_snaps


def query_events(db, time_window="24h", scope=None):
    cutoff = f"(datetime('now') - INTERVAL '{time_window}' HOUR)"
    sql = "SELECT id, scope, identity, kind, observed_at, details, source_time, source_label FROM events WHERE observed_at > ?"
    params = [cutoff]
    if scope:
        sql += " AND scope = ?"
        params.append(scope)
    sql += " ORDER BY observed_at ASC"
    return db.execute(sql, params).fetchall()


def count_events_since(db, time_window="24h", scope=None):
    cutoff = f"(datetime('now') - INTERVAL '{time_window}' HOUR)"
    sql = "SELECT COUNT(*) FROM events WHERE observed_at > ?"
    params = [cutoff]
    if scope:
        sql += " AND scope = ?"
        params.append(scope)
    row = db.execute(sql, params).fetchone()
    return row[0] if row else 0


def _collect(db, leases=None, router=None, hermes=None, proc=Path("/proc"), at=None, hostapd=None):
    now = at or datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    sources = {}

    def read(label, path):
        try:
            data = path.read_text(errors="replace")
        except OSError:
            sources[label] = "Unavailable"
            return None
        sources[label] = "Read"
        return data

    routes = read("IPv4 routes", proc / "net/route")
    via, interface = gateway(routes or "")
    leases_path = Path(leases) if isinstance(leases, str) else leases
    lease_file = leases_path or next((p for p in LEASE_FILES if p.is_file()), None)
    router_id = "gateway:" + router if router else "dhcp-scope"
    host = machine("collector", socket.gethostname(), "Collector", "Machine running Warden House.",
                   [["Default route", f"{via} via {interface}" if via else "No IPv4 gateway observed."]], "rack")
    services = local_services()
    sources["Local services"] = "Read" if services is not None else "Unavailable"
    host["nodes"].extend(services or [])
    machines = {host["id"]: host}
    for ip in dict.fromkeys([router, via]):
        if ip:
            machines["gateway:" + ip] = machine("gateway:" + ip, ip, "Router",
                "Router for the configured lease source." if ip == router else "Default gateway in the collector's route table.",
                [["IPv4 address", ip]], "router")
    edges = []
    if via:
        edges.append(dict(parent="gateway:" + via, target="collector", source="Route",
                          interface=interface, status="Recorded", name=host["name"]))
    db.execute("UPDATE edges SET current=0")

    arp_data = read("ARP", proc / "net/arp")
    if arp_data is not None:
        db.execute("INSERT OR IGNORE INTO sources VALUES (?)", ("collector",))
        db.execute("UPDATE edges SET current=0 WHERE scope=?", ("collector",))
        arp_obs = list(observations("ARP", arp_data, now.timestamp()))
        for obs in arp_obs:
            obs["parent"] = "collector"
            _insert_edge(db, "collector", obs, stamp, False, kind="ARP")

    dhcp_rows_list = []
    if lease_file:
        content = read("DHCP", lease_file)
        if content is not None:
            base_baseline_raw = not db.execute("SELECT 1 FROM sources WHERE scope=?", (router_id,)).fetchone()
            db.execute("INSERT OR IGNORE INTO sources VALUES (?)", (router_id,))
            for obs in observations("DHCP", content, now.timestamp()):
                obs["parent"] = router_id
                dhcp_rows_list.append(obs)
            if dhcp_rows_list:
                for obs in dhcp_rows_list:
                    _insert_edge(db, router_id, obs, stamp, bool(base_baseline_raw))
            else:
                db.execute("INSERT OR IGNORE INTO sources VALUES (?)", (router_id,))
                db.execute("UPDATE edges SET current=0 WHERE scope=?", (router_id,))
            try:
                modified = datetime.fromtimestamp(lease_file.stat().st_mtime, timezone.utc)
                sources["DHCP"] = "File updated " + modified.isoformat(timespec="seconds")
            except OSError:
                pass
    else:
        sources["DHCP"] = "No lease file"

    # Read hostapd client snapshots — Wi-Fi association evidence
    if hostapd is not None:
        hostapd_path = Path(hostapd) if isinstance(hostapd, str) else hostapd
        try:
            hp_content = hostapd_path.read_text(errors="replace")
        except OSError:
            sources["Wi-Fi APs"] = "Unavailable"
            hostapd = None

        if hostapd is not None and hp_content:
            ap_info, rows, errors, bad_count = parse_hostapd_json(hp_content.encode())
            if ap_info is not None:
                ap_scope_key = HOSTAPD_SCOPE_PREFIX + ap_info["bssid"]
                db.execute("INSERT OR IGNORE INTO sources VALUES (?)", (ap_scope_key,))
                db.execute(
                    """INSERT INTO edges(scope, identity, parent, source, facts, first_seen, last_seen, baseline, current)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1)
                       ON CONFLICT(scope, identity) DO UPDATE SET
                       facts=excluded.facts, last_seen=max(excluded.last_seen, edges.last_seen), current=1""",
                    (ap_scope_key, ap_scope_key, ap_scope_key, "hostapd",
                     json.dumps({"bssid": ap_info["bssid"], "interface": ap_info.get("interface",""),
                                 "type": "access-point"}), stamp, stamp),
                )
                machines[ap_scope_key] = machine(ap_scope_key, ap_scope_key, "Access point",
                    "OpenWrt access point on %s (%s MHz).%s" % (
                        ap_info.get("interface",""), ap_info.get("freq",""),
                        "\nRun hostapd_cli list_sta all_json for full export." if not rows else ""),
                    [], "access-point")
                inserted = 0
                for mac, info in rows:
                    identity = "device:" + mac
                    facts = json.dumps(info | {"ip": ""})
                    db.execute(
                        """INSERT INTO edges(scope, identity, parent, source, facts, first_seen, last_seen, baseline, current)
                           VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1)
                           ON CONFLICT(scope, identity) DO UPDATE SET
                           facts=excluded.facts, last_seen=max(excluded.last_seen, edges.last_seen), current=1""",
                        (ap_scope_key, identity, ap_scope_key, "hostapd", facts, stamp, stamp),
                    )
                    inserted += 1
                try:
                    modified = datetime.fromtimestamp(hostapd_path.stat().st_mtime, timezone.utc)
                    sources["Wi-Fi APs"] = ("File updated " + modified.isoformat(timespec="seconds")
                                            if inserted else "AP read — no stations")
                except OSError:
                    sources["Wi-Fi APs"] = ("Read — %d station(s)" % inserted) if inserted else "Read — empty"
            else:
                sources["Wi-Fi APs"] = "Invalid snapshot"
        elif hostapd is None:
            sources["Wi-Fi APs"] = "No snapshot provided"
    else:
        sources["Wi-Fi APs"] = "Not configured"

    # Record changes and emit events
    events = []
    try:
        new_snaps = record_changes(db, stamp, _get_prev_snapshots())
        if isinstance(new_snaps, tuple):
            _ev_tmp, new_snaps = new_snaps
            events = _ev_tmp
            _set_prev_snapshots(new_snaps)
    except Exception:
        pass

    rows = db.execute(
        """SELECT parent,source,facts,first_seen,last_seen,baseline,current
           FROM edges ORDER BY current DESC,last_seen DESC,source DESC,identity""").fetchall()

    if (lease_file and router_id == "dhcp-scope") or any(r[0] == "dhcp-scope" for r in rows):
        machines["dhcp-scope"] = machine("dhcp-scope", "DHCP leases", "DHCP inventory",
            "Lease source with no configured router address.", [], "router")
    # Access-point rooms appear when hostapd evidence exists
    ap_scope_keys = set(
        r[0] for r in rows if r[1] == "hostapd" and r[0].startswith(HOSTAPD_SCOPE_PREFIX))
    for scope_key in sorted(ap_scope_keys):
        if scope_key not in machines:
            iface_raw = ""
            freq_raw = ""
            try:
                row_facts = json.loads(
                    db.execute("SELECT facts FROM edges WHERE scope=? AND identity=? AND source='hostapd'",
                               (scope_key, scope_key)).fetchone()[0])
                iface_raw = row_facts.get("interface", "")
                freq_raw = row_facts.get("freq", "")
            except (sqlite3.Error, TypeError):
                pass
            intro = "OpenWrt access point on %s (%s MHz)." % (iface_raw or "", freq_raw or "")
            machines[scope_key] = machine(scope_key, scope_key, "Access point", intro, [], "access-point")
    for parent, source, facts, first, last, baseline, current in rows:
        d = json.loads(facts)
        # Skip the AP's own self-reference edge; AP room handled above.
        if source == "hostapd" and not d.get("mac"):
            continue
        if parent not in machines and parent.startswith("gateway:"):
            machines[parent] = machine(parent, parent[8:], "Router", "Previously configured DHCP router.", [], "router")
        target = "device:" + d["mac"]
        if current and source == "ARP" and d["ip"] == via and d["interface"] == interface:
            target = "gateway:" + via
        if target not in machines:
            machines[target] = machine(target, d.get("name") or d.get("ip", target), "Device",
                "Device identified by its observed MAC address.",
                [["IPv4 address", d.get("ip", "")], ["MAC address", d.get("mac", "")]])
        elif d.get("name") and machines[target]["name"] == d.get("ip"):
            machines[target]["name"] = d.get("name")
        status = "Recorded" if current else "Last known"
        edges.append(dict(**d, parent=parent, target=target, source=source, status=status,
                          first_seen=first, last_seen=last, baseline=bool(baseline)))
    netalertx_rows = 0
    netalertx_first = None
    non_collector_machines = set()
    for parent, source, facts, first, last, baseline, current in rows:
        if parent == IMPORT_SCOPE:
            netalertx_rows += 1
            if netalertx_first is None:
                netalertx_first = first
        d2 = json.loads(facts)
        if not d2.get("mac"):
            continue
        target_key = "device:" + d2["mac"]
        if target_key not in ("collector",):
            non_collector_machines.add(target_key)
    if netalertx_rows > 0:
        stale_label = "Stale import" if (netalertx_first and _age_hours(netalertx_first, now) > MAX_AGE_HOURS) \
                      else ("Imported" if netalertx_first else "Imported — age unknown")
        sources["Devices imported"] = stale_label
    elif "Devices imported" in sources:
        del sources["Devices imported"]
    agent = hermes_state(hermes, proc, now) if hermes else {"status": "Unavailable", "active": None}
    if agent.get("active") is not None and isinstance(host.get("nodes"), list):
        host["nodes"].append(["Hermes gateway", f'{agent["active"]} active agents reported by the local gateway.'])
    event_count = count_events_since(db)
    snapshot = dict(observed_at=stamp, sources=sources, machines=list(machines.values()),
                    connections=edges, hermes=agent, _fresh_start=len(non_collector_machines) == 0,
                    _imported_devices=netalertx_rows, _events=event_count)
    db.execute("CREATE TABLE IF NOT EXISTS latest(id INTEGER PRIMARY KEY, payload TEXT)")
    db.execute("INSERT OR REPLACE INTO latest VALUES(1,?)", (json.dumps(snapshot),))
    return snapshot


def collect(db, leases=None, router=None, hermes=None, proc=Path("/proc"), at=None, hostapd=None):
    with db:
        return _collect(db, leases, router, hermes, proc, at, hostapd)

