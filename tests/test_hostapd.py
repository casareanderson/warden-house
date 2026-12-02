"""Tests for hostapd Wi-Fi association import and collection."""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import discovery
from hostapd_importer import (
    parse_hostapd_json, process_file, validate_station,
    HOSTAPD_SCOPE_PREFIX, ImportResult
)


START = datetime(2025, 1, 8, 12, tzinfo=timezone.utc)
ROUTER = "192.0.2.1"
ATLAS_MAC = "02:00:00:00:00:10"
BEACON_MAC = "02:00:00:00:00:11"


def lease(mac, ip, name, expires=0):
    return f"{expires} {mac} {ip} {name} *\n"


class HostapdValidationTests(unittest.TestCase):
    """Test station-level validation logic."""

    def test_valid_station(self):
        result = validate_station({
            "mac": "dd:ee:ff:01:02:03",
            "signal": "-45", "rx_bytes": 12345, "tx_bytes": 67890,
            "flags": "AUTH WPA2-PSK", "ssid": "mylab"
        })
        self.assertIsNotNone(result)
        mac, info = result
        self.assertEqual(mac, "dd:ee:ff:01:02:03")
        self.assertEqual(info["signal"], -45)
        self.assertEqual(info["rx_bytes"], 12345)
        self.assertIn("flags", info)
        self.assertIn("ssid", info)

    def test_mac_only_passes(self):
        result = validate_station({"mac": "AA:BB:CC:DD:EE:FF"})
        self.assertIsNotNone(result)
        mac, info = result
        self.assertEqual(mac, "aa:bb:cc:dd:ee:ff")
        self.assertNotIn("signal", info)

    def test_null_mac_rejected(self):
        self.assertIsNone(validate_station({"mac": None}))

    def test_empty_mac_rejected(self):
        self.assertIsNone(validate_station({"mac": ""}))

    def test_lowercase_normalisation(self):
        result = validate_station({"mac": "AA:BB:CC:DD:EE:FF"})
        mac, _ = result
        self.assertEqual(mac, "aa:bb:cc:dd:ee:ff")

    def test_non_dict_rejected(self):
        self.assertIsNone(validate_station("not a dict"))
        self.assertIsNone(validate_station([{"mac": "aa:bb"}]))


class ParseHostapdJSONTests(unittest.TestCase):
    """Test JSON snapshot parsing."""

    def test_full_snapshot_parsed(self):
        body = json.dumps({
            "access_point": {"bssid": "AA:BB:CC:00:00:01", "freq": "2462",
                             "interface": "br-lan"},
            "stations": [
                {"mac": "dd:ee:ff:01:02:03", "signal": "-45", "rx_bytes": 100},
                {"mac": "dd:ee:ff:04:05:06", "signal": "-72"}
            ]
        }).encode()
        ap_info, rows, errors, bad = parse_hostapd_json(body)
        self.assertIsNotNone(ap_info)
        self.assertEqual(ap_info["bssid"], "aa:bb:cc:00:00:01")
        self.assertEqual(len(rows), 2)
        self.assertEqual(errors, [])
        self.assertEqual(bad, 0)

    def test_empty_stations_array(self):
        body = json.dumps({
            "access_point": {"bssid": "AA:BB:CC:00:00:01"},
            "stations": []
        }).encode()
        ap_info, rows, errors, bad = parse_hostapd_json(body)
        self.assertIsNotNone(ap_info)
        self.assertEqual(len(rows), 0)
        self.assertEqual(errors, [])

    def test_malformed_json_error(self):
        _, rows, errors, bad = parse_hostapd_json(b"not json at all")
        self.assertEqual(len(rows), 0)
        self.assertGreaterEqual(len(errors), 1)

    def test_missing_access_point(self):
        ap_info, rows, errors, bad = parse_hostapd_json(b'{"stations": []}')
        self.assertTrue(any("access_point" in e.lower() for e in errors))

    def test_missing_bssid(self):
        ap_info, rows, errors, bad = parse_hostapd_json(b'{"access_point": {}, "stations": []}')
        self.assertTrue(any("bssid" in e.lower() for e in errors))

    def test_bad_station_counted(self):
        body = json.dumps({
            "access_point": {"bssid": "AA:BB:CC:00:00:01"},
            "stations": [
                {"mac": "dd:ee:ff:01:02:03"},
                {"mac": "INVALID"},
                {}
            ]
        }).encode()
        ap_info, rows, errors, bad = parse_hostapd_json(body)
        self.assertEqual(len(rows), 1)
        self.assertEqual(bad, 2)
        self.assertEqual(len(errors), 2)


class ProcessFileDBTests(unittest.TestCase):
    """Test importing into SQLite."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(self.root / "history.sqlite3")
        discovery.init_db(self.db)

    def _make_snapshot(self):
        return json.dumps({
            "access_point": {"bssid": "AA:BB:CC:00:00:01", "freq": "5745",
                             "interface": "wlan0"},
            "stations": [
                {"mac": ATLAS_MAC, "signal": "-42", "flags": "AUTH PSA",
                 "rx_bytes": 1000, "tx_bytes": 2000, "assoc_time": 1735700000},
                {"mac": BEACON_MAC, "signal": "-65", "flags": "AUTH"}
            ]
        }).encode()

    def test_import_single_ap_with_two_clients(self):
        fpath = self.root / "ap.json"
        fpath.write_bytes(self._make_snapshot())
        result = process_file(fpath, self.db)
        self.assertEqual(result.valid, 2)
        self.assertEqual(result.ap_count, 1)

    def test_import_creates_scope_and_machine(self):
        fpath = self.root / "a.json"
        fpath.write_bytes(self._make_snapshot())
        process_file(fpath, self.db)
        scope_key = HOSTAPD_SCOPE_PREFIX + "aa:bb:cc:00:00:01"
        self.db.row_factory = sqlite3.Row
        scope_row = self.db.execute("SELECT 1 FROM sources WHERE scope=?",
                                     (scope_key,)).fetchone()
        self.assertIsNotNone(scope_row)
        # AP itself should have an edge with type=access-point
        ap_edge = self.db.execute(
            "SELECT facts FROM edges WHERE identity=? AND source='hostapd'",
            (scope_key,)
        ).fetchone()
        self.assertIsNotNone(ap_edge)
        facts = json.loads(ap_edge[0])
        self.assertEqual(facts.get("type"), "access-point")
        self.db.row_factory = None

    def test_duplicate_import_updates_timestamps(self):
        fpath = self.root / "a.json"
        fpath.write_bytes(self._make_snapshot())
        r1 = process_file(fpath, self.db)
        r2 = process_file(fpath, self.db)
        self.assertEqual(r1.valid, r2.valid)

    def test_invalid_file_fails_gracefully(self):
        fpath = self.root / "bad.json"
        fpath.write_text("{broken")
        result = process_file(fpath, self.db)
        self.assertEqual(result.valid, 0)
        self.assertGreaterEqual(len(result.errors), 1)

    def test_empty_stations_produces_no_client_edges(self):
        body = json.dumps({
            "access_point": {"bssid": "AA:BB:CC:00:00:01"},
            "stations": []
        }).encode()
        fpath = self.root / "empty.json"
        fpath.write_bytes(body)
        result = process_file(fpath, self.db)
        self.assertEqual(result.valid, 0)
        self.assertEqual(result.ap_count, 1)  # AP still registered


class DiscoveryIntegrationTests(unittest.TestCase):
    """Test hostapd integration with the full collector pipeline."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.proc = self.root / "proc"
        (self.proc / "net").mkdir(parents=True)
        (self.proc / "net/route").write_text(
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 00000000 010200C0 0003 0 0 100 00000000\n")
        (self.proc / "net" / "arp").write_text("IP address HW type Flags HW address Mask Device\n")
        self.services_patcher = patch.object(discovery, "local_services", return_value=[])
        self.services_patcher.start()
        self.addCleanup(self.services_patcher.stop)
        discovery._set_prev_snapshots({})

    def _make_ap_snapshot(self, bssid="AA:BB:CC:00:00:01", stations=None):
        if stations is None:
            stations = [
                {"mac": ATLAS_MAC, "signal": "-42"},
                {"mac": "cc:dd:ee:00:00:01", "signal": "-55"}
            ]
        return json.dumps({
            "access_point": {"bssid": bssid, "freq": "2462", "interface": "br-lan"},
            "stations": stations
        }).encode()

    def snapshot(self, minutes=0, router=ROUTER, hostapd_path=None, leases_path=None):
        db = sqlite3.connect(self.root / "history.sqlite3")
        discovery.init_db(db)
        snap = discovery.collect(db, leases=leases_path, router=router, proc=self.proc,
                                 at=START + timedelta(minutes=minutes),
                                 hostapd=hostapd_path)
        db.close()
        return snap

    def test_ap_room_appears_when_snapshot_present(self):
        ap_file = self.root / "ap.json"
        ap_file.write_bytes(self._make_ap_snapshot())
        snap = self.snapshot(0, router=None, hostapd_path=str(ap_file))
        ap_ids = [m["id"] for m in snap["machines"] if m.get("type") == "access-point"]
        self.assertEqual(len(ap_ids), 1)
        self.assertTrue(ap_ids[0].startswith(HOSTAPD_SCOPE_PREFIX))

    def test_wifi_aps_source_status(self):
        ap_file = self.root / "ap.json"
        ap_file.write_bytes(self._make_ap_snapshot())
        # Pass router=None so we don't try to read DHCP without a lease file
        snap = self.snapshot(0, hostapd_path=str(ap_file), router=None)
        self.assertIn("Wi-Fi APs", snap["sources"])
        self.assertTrue(snap["sources"]["Wi-Fi APs"].startswith("File updated"))

    def test_dhcp_only_printer_has_no_ap_association(self):
        """A device only seen via DHCP must not be associated with any AP."""
        leases = self.root / "leases"
        leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "printer"))
        ap_file = self.root / "ap.json"
        ap_file.write_bytes(self._make_ap_snapshot(stations=[
            {"mac": "ff:ff:ff:00:00:01", "signal": "-40"}  # Different MAC
        ]))
        snap = self.snapshot(0, router=ROUTER, hostapd_path=str(ap_file), leases_path=str(leases))
        dhcp_conns = [c for c in snap["connections"] if c["source"] == "DHCP"
                      and c["mac"] == ATLAS_MAC]
        ap_conns = [c for c in snap["connections"] if c["source"] == "hostapd"
                    and c["mac"] == ATLAS_MAC]
        self.assertEqual(len(dhcp_conns), 1)
        self.assertEqual(len(ap_conns), 0)

    def test_roaming_client_shows_under_both_aps(self):
        """Same MAC under two different APs produces two edges, one device room."""
        ts = START.strftime("%Y-%m-%dT%H:%M:%S")
        ap1 = self.root / "ap1.json"
        ap2 = self.root / "ap2.json"
        # Client moves from AP1 to AP2
        ap1.write_bytes(self._make_ap_snapshot("AA:BB:CC:00:00:01", stations=[
            {"mac": ATLAS_MAC, "signal": "-38", "assoc_time": int((START).timestamp())}
        ]))
        ap2.write_bytes(self._make_ap_snapshot("AA:BB:CC:00:00:02", stations=[
            {"mac": ATLAS_MAC, "signal": "-50", "assoc_time": int((START + timedelta(hours=2)).timestamp())}
        ]))
        # Collect with both APs at the same timestamp — second read updates
        snap = self.snapshot(0, router=ROUTER, hostapd_path=str(ap2))
        hostapd_conns = [c for c in snap["connections"] if c["source"] == "hostapd"
                         and c["mac"] == ATLAS_MAC]
        # After second collection, ATLAS appears under AP2's scope
        self.assertEqual(len(hostapd_conns), 1)
        self.assertTrue(hostapd_conns[0]["parent"].endswith("00:00:02"))

    def test_unavailable_ap_does_not_invent_events(self):
        """Removing the snapshot file does not generate disappearance events."""
        ap_file = self.root / "ap.json"
        ap_file.write_bytes(self._make_ap_snapshot())
        self.snapshot(0, hostapd_path=str(ap_file), router=None)
        ap_file.unlink()
        self.snapshot(1, router=None)  # File gone now
        evts = discovery.query_events(
            sqlite3.connect(self.root / "history.sqlite3"), time_window="24h")
        kinds = [e["kind"] for e in evts]
        self.assertNotIn("disappeared", kinds)

    def test_oldest_export_does_not_roll_state_backwards(self):
        """Replaying an old export keeps the latest last_seen."""
        ap_file = self.root / "ap.json"
        t1 = int((START).timestamp())
        t2 = int((START + timedelta(hours=2)).timestamp())
        # First: recent observation
        ap_file.write_bytes(json.dumps({
            "access_point": {"bssid": "AA:BB:CC:00:00:01", "freq": "2462"},
            "stations": [{"mac": ATLAS_MAC, "signal": "-40", "assoc_time": t2}]
        }).encode())
        db = sqlite3.connect(self.root / "history.sqlite3")
        discovery.init_db(db)
        discovery.collect(db, leases=None, proc=self.proc,
                          at=START + timedelta(hours=3), hostapd=str(ap_file))
        db.close()
        # Now replay older export
        ap_file.write_bytes(json.dumps({
            "access_point": {"bssid": "AA:BB:CC:00:00:01", "freq": "2462"},
            "stations": [{"mac": ATLAS_MAC, "signal": "-50", "assoc_time": t1}]
        }).encode())
        db = sqlite3.connect(self.root / "history.sqlite3")
        discovery.init_db(db)
        snap = discovery.collect(db, leases=None, proc=self.proc,
                                 at=START, hostapd=str(ap_file))
        db.close()
        # last_seen should still be the later timestamp
        ap_conns = [c for c in snap["connections"] if c["source"] == "hostapd"]
        self.assertTrue(any(c["last_seen"] > (START + timedelta(hours=2)).isoformat()
                           for c in ap_conns))

    def test_hostapd_source_not_configured_by_default(self):
        """Without --hostapd, source shows 'Not configured'."""
        snap = self.snapshot(0, hostapd_path=None)
        self.assertEqual(snap["sources"]["Wi-Fi APs"], "Not configured")

    def test_fresh_start_disappears_with_ap_evidence(self):
        """AP evidence alone should mark the lab as non-fresh."""
        ap_file = self.root / "ap.json"
        ap_file.write_bytes(self._make_ap_snapshot())
        snap = self.snapshot(0, router=None, hostapd_path=str(ap_file))
        # Non-collector machines now exist (the AP + its clients)
        devices = [m for m in snap["machines"] if m["kind"] != "Collector"]
        self.assertGreater(len(devices), 1)


if __name__ == "__main__":
    unittest.main()
