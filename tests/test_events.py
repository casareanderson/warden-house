"""Tests for change journal events across collections."""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import discovery
from importer import IMPORT_SCOPE


START = datetime(2025, 1, 8, 12, tzinfo=timezone.utc)
ROUTER = "192.0.2.1"
ATLAS_MAC = "02:00:00:00:00:10"
BEACON_MAC = "02:00:00:00:00:11"


def lease(mac, ip, name, expires=0):
    return f"{expires} {mac} {ip} {name} *\n"


class ChangeJournalTests(unittest.TestCase):
    """Test the per-source change journal functionality."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.proc = self.root / "proc"
        (self.proc / "net").mkdir(parents=True)
        (self.proc / "net/route").write_text(
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 00000000 010200C0 0003 0 0 100 00000000\n")
        # ARP file has only header — no actual observations
        (self.proc / "net/arp").write_text(
            "IP address HW type Flags HW address Mask Device\n")
        self.leases = self.root / "dnsmasq.leases"
        self.services_patcher = patch.object(discovery, "local_services", return_value=[])
        self.services_patcher.start()
        self.addCleanup(self.services_patcher.stop)
        # Reset cross-test state
        discovery._set_prev_snapshots({})

    def snapshot(self, minutes=0, router=ROUTER):
        db = sqlite3.connect(self.root / "history.sqlite3")
        discovery.init_db(db)
        snap = discovery.collect(db, self.leases, router, proc=self.proc,
                                 at=START + timedelta(minutes=minutes))
        db.close()
        return snap

    def events_since(self, minutes=0, scope=None):
        """Query events from DB created by a snapshot call."""
        db = sqlite3.connect(self.root / "history.sqlite3")
        rows = discovery.query_events(db, time_window="24h", scope=scope)
        events = []
        for r in rows:
            events.append({
                "id": r[0], "scope": r[1], "identity": r[2], "kind": r[3],
                "observed_at": r[4], "details": json.loads(r[5]) if r[5] else {},
                "source_time": r[6], "source_label": r[7]})
        db.close()
        return events

    def test_new_device_event_on_first_appearance(self):
        """Adding a MAC not seen before creates a new_device event."""
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)
        evts = self.events_since()
        kinds = [e["kind"] for e in evts]
        self.assertIn("new_device", kinds)
        dev = [e for e in evts if e["kind"] == "new_device"][0]
        self.assertEqual(dev["scope"], "gateway:" + ROUTER)
        self.assertEqual(dev["identity"], "device:" + ATLAS_MAC)
        self.assertEqual(dev["details"]["ip"], "192.0.2.10")

    def test_ip_change_event(self):
        """Changing IP generates a 'changed' event."""
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.20", "atlas"))
        self.snapshot(1)
        evts = self.events_since()
        changed = [e for e in evts if e["kind"] == "changed"]
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]["details"]["ip"]["from"], "192.0.2.10")
        self.assertEqual(changed[0]["details"]["ip"]["to"], "192.0.2.20")

    def test_identical_input_no_new_event(self):
        """Repeated identical input doesn't generate extra events."""
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)
        self.snapshot(1)
        self.snapshot(2)
        evts = self.events_since()
        kinds = [e["kind"] for e in evts]
        self.assertEqual(kinds.count("new_device"), 1)
        self.assertNotIn("changed", kinds)

    def test_source_failure_no_invented_events(self):
        """Source unavailable does not invent disappearance events."""
        # Add device first
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)
        # Remove file entirely — source becomes unavailable
        self.leases.unlink()
        self.snapshot(1)
        evts = self.events_since()
        kinds = [e["kind"] for e in evts]
        # No disappearance events should be generated for source failure
        self.assertNotIn("disappeared", kinds)

    def test_return_after_source_restored(self):
        """Restoring source with existing data shows no spurious events."""
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)  # ATLAS appears -> new_device event
        old_lease = self.leases.read_text()
        self.leases.unlink()  # Remove file
        self.snapshot(1)  # Source unavailable - no disappearance events
        self.leases.write_text(old_lease)  # File returns
        self.snapshot(2)  # Data comes back naturally
        evts = self.events_since()
        # There should be exactly one new_device from step 0
        # No invented disappearance during source failure
        new_devs = [e for e in evts if e["kind"] == "new_device"]
        self.assertEqual(len(new_devs), 1)

    def test_two_devices_baseline_then_add(self):
        """Two devices where B appears after A already exists."""
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)
        until = int((START + timedelta(minutes=3)).timestamp())
        self.leases.write_text(
            lease(ATLAS_MAC, "192.0.2.10", "atlas") +
            lease(BEACON_MAC, "192.0.2.11", "beacon", until))
        self.snapshot(1)
        evts = self.events_since()
        kinds = [e["kind"] for e in evts]
        self.assertEqual(kinds.count("new_device"), 2)
        # Check baselines match expected test criteria
        snap = self.snapshot(1)
        dhcp_conns = [r for r in snap["connections"] if r["source"] == "DHCP"]
        atlas_b = [c for c in dhcp_conns if c.get("mac") == ATLAS_MAC][0]
        beacon_b = [c for c in dhcp_conns if c.get("mac") == BEACON_MAC][0]
        self.assertTrue(atlas_b["baseline"])
        self.assertFalse(beacon_b["baseline"])

    def test_events_query_returns_matching_records(self):
        """query_events returns correctly typed records."""
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)
        evts = self.events_since()
        self.assertGreaterEqual(len(evts), 1)
        for e in evts:
            self.assertIsInstance(e["id"], int)
            self.assertIsInstance(e["kind"], str)
            self.assertIsInstance(e["details"], dict)

    def test_count_events_since(self):
        """count_events_since returns correct counts."""
        self.leases.write_text(lease(ATLAS_MAC, "192.0.2.10", "atlas"))
        self.snapshot(0)
        self.snapshot(1)  # repeat same data
        db = sqlite3.connect(self.root / "history.sqlite3")
        count = discovery.count_events_since(db)
        db.close()
        self.assertEqual(count, 1)  # Only initial new_device


if __name__ == "__main__":
    unittest.main()
