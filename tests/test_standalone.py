"""Regression checks for discovery history and the distributable game."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import agent_bridge
import build
import discovery
from house import ASSETS


START = datetime(2025, 1, 8, 12, tzinfo=timezone.utc)
ROUTER = "192.0.2.1"
ATLAS = "02:00:00:00:00:10"
BEACON = "02:00:00:00:00:11"


def lease(mac, ip, name, expires=0):
    return f"{expires} {mac} {ip} {name} *\n"


class DiscoveryTests(unittest.TestCase):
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
        self.leases = self.root / "dnsmasq.leases"
        services = patch.object(discovery, "local_services", return_value=[])
        services.start()
        self.addCleanup(services.stop)

    def snapshot(self, minutes=0, router=ROUTER):
        # Every collection opens a new SQLite connection, as separate CLI runs do.
        db = sqlite3.connect(self.root / "history.sqlite3")
        try:
            discovery.init_db(db)
            return discovery.collect(db, self.leases, router, proc=self.proc,
                                     at=START + timedelta(minutes=minutes))
        finally:
            db.close()

    @staticmethod
    def leases_by_mac(snapshot):
        return {r["mac"]: r for r in snapshot["connections"] if r["source"] == "DHCP"}

    def test_router_history_survives_restart_and_renewal(self):
        self.assertEqual(self.snapshot()["sources"]["DHCP"], "Unavailable")
        self.leases.write_text(lease(ATLAS, "192.0.2.10", "atlas"))
        first = self.leases_by_mac(self.snapshot(1))[ATLAS]
        self.assertTrue(first["baseline"])
        self.assertEqual(first["parent"], "gateway:" + ROUTER)

        until = int((START + timedelta(minutes=3)).timestamp())
        self.leases.write_text(lease(ATLAS, "192.0.2.20", "atlas") +
                               lease(BEACON, "192.0.2.11", "beacon", until))
        later = self.leases_by_mac(self.snapshot(2))
        self.assertEqual(set(later), {ATLAS, BEACON})
        self.assertEqual(later[ATLAS]["first_seen"], first["first_seen"])
        self.assertEqual(later[ATLAS]["target"], first["target"])
        self.assertEqual(later[ATLAS]["ip"], "192.0.2.20")
        self.assertFalse(later[BEACON]["baseline"])
        expired = self.leases_by_mac(self.snapshot(3))[BEACON]
        self.assertEqual(expired["status"], "Last known")
        self.assertEqual(expired["last_seen"], later[BEACON]["last_seen"])

        self.leases.write_text(lease(BEACON, "192.0.2.11", "beacon"))
        current = self.snapshot(4)
        renewed = self.leases_by_mac(current)[BEACON]
        self.assertEqual(renewed["status"], "Recorded")
        self.assertEqual(renewed["first_seen"], later[BEACON]["first_seen"])
        self.assertEqual(agent_bridge.read_latest(self.root), current)
        request = {"id": 1, "method": "tools/call", "params": {"name": "router_additions"}}
        reply = agent_bridge.handle(request, self.root)["result"]
        additions = json.loads(reply["content"][0]["text"])["additions"]
        self.assertEqual(additions, [renewed])

    def test_empty_baseline_is_real_and_arp_has_its_own_scope(self):
        self.leases.write_text("")
        self.snapshot(router=None)
        self.arp.write_text(
            f"192.0.2.10 0x1 0x2 {ATLAS} * eth0\n"
            f"{ROUTER} 0x1 0x2 {BEACON} * eth0\n"
            "192.0.2.99 0x1 0x0 00:00:00:00:00:00 * eth0\n")
        self.leases.write_text(lease(ATLAS, "192.0.2.10", "atlas"))
        result = self.snapshot(1, router=None)
        dhcp = self.leases_by_mac(result)[ATLAS]
        self.assertFalse(dhcp["baseline"])
        self.assertEqual(dhcp["parent"], "dhcp-scope")
        peers = [r for r in result["connections"] if r["source"] == "ARP"]
        self.assertEqual({p["target"] for p in peers}, {"gateway:" + ROUTER, dhcp["target"]})
        self.assertTrue(all(p["parent"] == "collector" for p in peers))
        self.assertEqual(len(peers), 2)
        scoped = [e for e in self.snapshot(2)["connections"] if e["source"] == "DHCP" and e["mac"] == ATLAS]
        by_parent = {e["parent"]: e for e in scoped}
        self.assertTrue(by_parent["gateway:" + ROUTER]["baseline"])
        self.assertEqual(by_parent["dhcp-scope"]["status"], "Last known")

    def test_gateway_activity_requires_recent_matching_process(self):
        state = self.root / "gateway_state.json"
        state.write_text(json.dumps({"updated_at":START.isoformat(), "pid":17,
                                     "gateway_state":"running", "active_agents":2}))
        self.assertIsNone(discovery.hermes_state(state, self.proc, START)["active"])
        (self.proc / "17").mkdir()
        (self.proc / "17/cmdline").write_bytes(b"/opt/hermes\0gateway\0")
        self.assertEqual(discovery.hermes_state(state, self.proc, START)["active"], 2)
        self.assertIsNone(discovery.hermes_state(state, self.proc, START + timedelta(hours=1))["active"])


class PackagedEntryPointTests(unittest.TestCase):
    def test_packaged_cli_assets_and_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "dist/warden-house.pyz"
            with patch.object(build, "OUTPUT", archive):
                build.build()
            with ZipFile(archive) as z:
                self.assertFalse(any(n.endswith((".sqlite3", ".env")) for n in z.namelist()))
                self.assertTrue(set(ASSETS).issubset(z.namelist()))
            assets = """
import sys
sys.path.insert(0, sys.argv[1])
import house
assert b'data-source="collector"' in house.response("/", b"{}")[2]
assert all(house.response("/"+name, b"{}")[2] for name in house.ASSETS)
assert house.response("/history.sqlite3", b"{}")[0] == 404
"""
            subprocess.run([sys.executable, "-I", "-c", assets, str(archive)], cwd=root, check=True)
            leases = root / "example.leases"
            leases.write_text(lease(ATLAS, "192.0.2.10", "atlas"))
            cmd = [sys.executable, str(archive), "--state-dir", str(root / "state")]
            output = subprocess.check_output(cmd + ["--once", "--leases", str(leases),
                                                     "--router", ROUTER], cwd=root)
            snapshot = json.loads(output)
            self.assertTrue(any(e.get("mac") == ATLAS for e in snapshot["connections"]))
            messages = [
                {"id":1, "method":"initialize", "params":{"protocolVersion":"2025-06-18"}},
                {"method":"notifications/initialized"},
                {"id":2, "method":"tools/list"},
                {"id":3, "method":"tools/call", "params":{"name":"house_inventory"}},
                {"id":4, "method":"tools/call", "params":{"name":"router_additions"}},
            ]
            stream = "\n".join(json.dumps(dict(m, jsonrpc="2.0")) for m in messages) + "\n"
            replies = subprocess.check_output(cmd + ["--mcp"], input=stream, text=True, cwd=root)
            parsed = [json.loads(line) for line in replies.splitlines()]
            self.assertEqual([r["id"] for r in parsed], [1,2,3,4])
            self.assertEqual(parsed[0]["result"]["protocolVersion"], "2025-06-18")
            names = {tool["name"] for tool in parsed[1]["result"]["tools"]}
            self.assertEqual(names, {"house_inventory", "router_additions", "events_query"})
            self.assertEqual(json.loads(parsed[2]["result"]["content"][0]["text"]), snapshot)
            self.assertEqual(json.loads(parsed[3]["result"]["content"][0]["text"])["additions"], [])


if __name__ == "__main__":
    unittest.main()
