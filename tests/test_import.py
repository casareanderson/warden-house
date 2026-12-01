"""Tests for NetAlertX import, fresh-start detection, and edge cases."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import discovery
from importer import parse_netalertx_json, process_file, load_example, validate_row, IMPORT_SCOPE


class ImportValidationTests(unittest.TestCase):
    """Validate row-level parsing logic."""

    def test_valid_mac_with_name(self):
        result = validate_row({"devMAC": "AA:BB:CC:DD:EE:01", "devName": "My Router"})
        self.assertIsNotNone(result)
        mac, info = result
        self.assertEqual(mac, "aa:bb:cc:dd:ee:01")
        self.assertEqual(info["name"], "My Router")

    def test_valid_mac_without_name(self):
        result = validate_row({"devMAC": "11:22:33:44:55:66"})
        self.assertIsNotNone(result)
        mac, info = result
        self.assertEqual(mac, "11:22:33:44:55:66")
        self.assertNotIn("name", info)

    def test_null_mac_is_rejected(self):
        self.assertIsNone(validate_row({"devMAC": None}))

    def test_empty_mac_is_rejected(self):
        self.assertIsNone(validate_row({"devMAC": ""}))

    def test_lowercase_normalisation(self):
        result = validate_row({"devMAC": "AA:BB:CC:DD:EE:FF"})
        mac, _ = result
        self.assertEqual(mac, "aa:bb:cc:dd:ee:ff")

    def test_various_key_names_accepted(self):
        # Test with lowercase devMac (alternative API key)
        result = validate_row({"devMac": "ab:cd:ef:01:02:03", "devName": "Alt Key"})
        mac, info = result
        self.assertEqual(mac, "ab:cd:ef:01:02:03")
        self.assertEqual(info["name"], "Alt Key")


class ParseNetAlertXJSONTests(unittest.TestCase):
    """Test the two documented JSON formats from NetAlertX export."""

    def test_data_array_format(self):
        body = b'{"data": [{"devName":"R1","devMAC":"AA:BB:CC:DD:EE:01"}], "columns":["devName","devMAC"]}'
        rows, errors, bad = parse_netalertx_json(body)
        self.assertEqual(len(rows), 1)
        self.assertEqual(errors, [])
        self.assertEqual(bad, 0)

    def test_bare_array_format(self):
        body = b'[{"devName":"R1","devMAC":"AA:BB:CC:DD:EE:01"}, {"devName":"R2","devMAC":"AA:BB:CC:DD:EE:02"}]'
        rows, errors, bad = parse_netalertx_json(body)
        self.assertEqual(len(rows), 2)
        self.assertEqual(errors, [])
        self.assertEqual(bad, 0)

    def test_malformed_json_error(self):
        _, errors, bad = parse_netalertx_json(b"not json at all")
        self.assertEqual(len(errors), 1)
        self.assertEqual(bad, 0)

    def test_missing_data_key_error(self):
        _, errors, bad = parse_netalertx_json(b'{"other": "data"}')
        self.assertIn("data", errors[0])

    def test_non_array_data_error(self):
        _, errors, bad = parse_netalertx_json(b'{"data": "string"}')
        self.assertIn("data", errors[0])
        self.assertEqual(bad, 0)

    def test_bad_rows_are_counted(self):
        body = b'''{"data": [
          {"devName":"Good","devMAC":"AA:BB:CC:DD:EE:01"},
          {"devName":"Bad","devMAC":"NOT-A-MAC"},
          {"devName":"No MAC","devIP":"1.2.3.4"}
        ]}'''
        rows, errors, bad = parse_netalertx_json(body)
        self.assertEqual(len(rows), 1)
        self.assertEqual(bad, 2)
        self.assertEqual(len(errors), 2)

    def test_example_dataset(self):
        data = load_example()
        rows, errors, bad = parse_netalertx_json(data.encode())
        self.assertEqual(len(rows), 1)
        self.assertEqual(bad, 2)
        self.assertEqual(len(errors), 2)



class ProcessFileDBTests(unittest.TestCase):
    """Test importing into a real SQLite database."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(self.root / "history.sqlite3")
        discovery.init_db(self.db)

    def test_import_single_device(self):
        example = load_example()
        fpath = self.root / "devices.json"
        fpath.write_text(example)
        result = process_file(fpath, self.db)
        self.assertEqual(result.valid, 1)
        self.assertEqual(result.skipped, 2)

    def test_import_creates_source_record(self):
        example = load_example()
        fpath = self.root / "d.json"
        fpath.write_text(example)
        process_file(fpath, self.db)
        scope = self.db.execute("SELECT 1 FROM sources WHERE scope=?;", (IMPORT_SCOPE,)).fetchone()
        self.assertIsNotNone(scope)

    def test_duplicate_import_updates_existing(self):
        example = load_example()
        fpath = self.root / "d.json"
        fpath.write_text(example)
        r1 = process_file(fpath, self.db)
        r2 = process_file(fpath, self.db)
        self.assertEqual(r1.valid, r2.valid)  # Same count on re-import

    def test_nonexistent_file_fails_gracefully(self):
        result = process_file(Path("/no/such/file.json"), self.db)
        self.assertGreaterEqual(len(result.errors), 1)

    def test_malformed_file_produces_errors(self):
        fpath = self.root / "bad.json"
        fpath.write_text("{this is broken!")
        result = process_file(fpath, self.db)
        self.assertEqual(result.valid, 0)
        self.assertEqual(len(result.errors), 1)

    def test_empty_file_no_rows(self):
        fpath = self.root / "empty.json"
        fpath.write_text("")
        result = process_file(fpath, self.db)
        self.assertEqual(result.valid, 0)


import tempfile
# Re-import needed modules in class scope
import tempfile


class FreshStartDetectionTests(unittest.TestCase):
    """Test that the collector correctly detects fresh starts."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.proc = self.root / "proc"
        (self.proc / "net").mkdir(parents=True)
        (self.proc / "net/route").write_text(
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 00000000 010200C0 0003 0 0 100 00000000\n")
        self.arp = self.proc / "net/arp"
        self.arp.write_text("IP address HW type Flags HW address Mask Device\n")
        self.leases_file = self.root / "dnsmasq.leases"
        self.leases_file.touch()

    def snapshot(self):
        db = sqlite3.connect(self.root / "history.sqlite3")
        discovery.init_db(db)
        snap = discovery.collect(db, self.leases_file, proc=self.proc)
        db.close()
        return snap

    def test_fresh_start_has_no_devices(self):
        snap = self.snapshot()
        self.assertTrue(snap["_fresh_start"])
        self.assertEqual(snap.get("_imported_devices", 0), 0)

    def test_fresh_start_disappears_after_arp(self):
        self.arp.write_text("192.0.2.10 0x1 0x2 aa:bb:cc:dd:ee:01 * eth0\n")
        snap = self.snapshot()
        self.assertFalse(snap["_fresh_start"])

    def test_fresh_start_disappears_after_dhcp(self):
        # Use far-future expiry so lease doesn't expire before the test runs
        self.leases_file.write_text("2000000000 aa:bb:cc:dd:ee:01 192.0.2.10 atlas *\n")
        snap = self.snapshot()
        self.assertFalse(snap["_fresh_start"])

    def test_arp_only_marks_collector_not_fresh(self):
        self.arp.write_text("192.0.2.10 0x1 0x2 aa:bb:cc:dd:ee:01 * eth0\n")
        snap = self.snapshot()
        self.assertFalse(snap["_fresh_start"])
        devices = [m for m in snap["machines"] if m["kind"] == "Device"]
        self.assertEqual(len(devices), 1)


class EdgeCaseTests(unittest.TestCase):
    """Regression tests for tricky edge cases."""

    def test_bridged_mac_does_not_become_router_client(self):
        """An imported device alone should never become a newly leased router client."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        db = sqlite3.connect(root / "h.sqlite3")
        discovery.init_db(db)
        ex = load_example()
        fpath = root / "ex.json"
        fpath.write_text(ex)
        process_file(fpath, db)
        # Now collect local evidence only (no DHCP lease for imported MAC)
        proc = root / "proc"
        (proc / "net").mkdir(parents=True)
        (proc / "net/route").write_text(
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
            "eth0 00000000 010200C0 0003 0 0 100 00000000\n")
        (proc / "net/arp").write_text(
            "IP address HW type Flags HW address Mask Device\n")
        snap = discovery.collect(db, proc=proc)
        # The imported MAC should NOT appear as a DHCP client under any gateway scope
        dhcp_roots = [e for e in snap["connections"] if e["source"] == "DHCP"
                      and e.get("mac") == "aa:bb:cc:dd:ee:01"]
        self.assertEqual(len(dhcp_roots), 0)
        # But it should still be present from import
        import_devs = [e for e in snap["connections"] if e.get("mac") == "aa:bb:cc:dd:ee:01"]
        self.assertEqual(len(import_devs), 1)
        self.assertEqual(import_devs[0]["parent"], IMPORT_SCOPE)


if __name__ == "__main__":
    unittest.main()
