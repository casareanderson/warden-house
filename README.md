# Warden House

Warden House turns a Linux machine’s view of its network into a playable Phaser platformer. A host, an observed device or a gateway gets a room. Running services on the collector become cartridges you can inspect. The game uses Warden’s shield, dark console panels and blue and cyan accents.

## Screenshots

The bundled fictional inventory has seven rooms. Jump onto a doorway in the machine hall or choose a machine from the directory.

![The player stands beside the Atlas and Beacon doorways, with the seven-machine directory below the game.](docs/screenshots/machine-hall.png)

In **Connections**, filter the example router’s leases to see which clients the collector first observed after its baseline.

![Beacon’s expanded DHCP record shows its example address, 192.0.2.11, and its first and last observation times.](docs/screenshots/router-connections.png)

## How it compares with NetAlertX

NetAlertX can scan multiple networks and send a notification when it discovers a device. Warden House uses one Linux collector’s observations to build a house you can explore. For example, open Beacon’s room, or inspect its router lease in **Connections** to see when the collector first recorded it. You can also bring a NetAlertX device export into Warden House. [NetAlertX features](https://github.com/netalertx/NetAlertX#features)

## Build and run

Use Python 3.9 or later with SQLite and a modern browser. On the Linux machine whose network you want to observe, run these commands from the source directory.

```sh
python3 build.py
python3 dist/warden-house.pyz
```

Open `http://127.0.0.1:8080/`. The executable includes the collector, console, game engine and assets. Copy the single `.pyz` to another machine with Python to run it there. From a checkout, `python3 house.py` runs the same application. Open `index.html` directly to explore the fictional example.

Use the arrows or A/D to walk, and Space, W or Up to jump. Land on a glowing ledge to enter a room, bump a cartridge from below to read it, and land on OUT to leave. The machine directory also takes you directly to any room. Large inventories have connecting hallways. Touch controls appear on small screens.

## See what the router added

The collector reads the local IPv4 default route, ARP cache and running systemd services. It checks common dnsmasq lease paths automatically. When collecting on another host, supply a readable lease file or a periodically refreshed export from your router. Give the address of the router that actually issued those leases. For example, use the following command with your own path and address.

```sh
python3 dist/warden-house.pyz --leases /path/to/dhcp.leases --router 192.0.2.1
```

Open **Connections**, select the router under **Scope**, and enable **Only DHCP clients first seen after baseline**. Expand a record to see its hostname when provided, IP, MAC, lease expiry and first and last observation. **Enter** opens the peer’s room. The sources panel shows the lease file modification time so you can tell how old an export is.

| Evidence | What it establishes |
| --- | --- |
| Default route | Which gateway and interface the collector uses |
| ARP | An IPv4/MAC mapping in the collector’s neighbour cache |
| DHCP | An unexpired lease in the configured router’s file |
| Last known | A previously observed record absent from the latest read, or a source currently unavailable |

The first successful read of each source establishes its baseline. Later appearances are keyed by MAC for DHCP. A first observation can happen well after a device joined. A lease can persist after a device disconnects. IP and hostname changes on subsequent reads update the existing record. A changed or randomized MAC gets a separate identity. Without a router address, lease records appear under **DHCP leases**. Wi-Fi association, switch port, IPv6 and services on remote devices require other evidence sources.

The collection interval is 30 seconds. History persists in `$XDG_STATE_HOME/warden-house/history.sqlite3` or `~/.local/state/warden-house/history.sqlite3`. Use a separate `--state-dir` for each lab. Use `--once` to collect, update history and print JSON. The local service serves the current snapshot at `/api/inventory`. The executable includes fictional sample data. Runtime observations stay in the chosen state directory.

## Connect Hermes

The executable also serves two read-only MCP tools over stdio. Point the server at the state directory used by the collector. Merge this entry into the Hermes profile’s `config.yaml`, replacing the example paths. The collector and Hermes need access to the same saved snapshot. [Hermes MCP configuration](https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp)

```yaml
mcp_servers:
  warden_house:
    command: python3
    args: ["/path/to/warden-house.pyz", "--mcp", "--state-dir", "/path/to/warden-house-state"]
```

Start a Hermes session and ask “Which DHCP clients did this collector first see after its initial baseline?” The `router_additions` tool returns the evidence and observation times. The `house_inventory` tool returns the same snapshot as the game, including its collection time.

When running alongside Hermes, the collector can also read `$HERMES_HOME/gateway_state.json`. Supply a different file with `--hermes-state`. The UI reports aggregate activity only for a fresh, running gateway with a matching local process. A remote or stale gateway can still query the inventory through MCP if its process has access to the database.

## Checks and distribution

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python3 build.py
```

The optional Playwright gameplay check uses the fictional example. Serve the source directory using `python3 -m http.server 8080 --bind 127.0.0.1`, install Playwright and its Chromium browser in a test environment, then run `python3 tests/browser_check.py`. The collector service on port 8080 must be stopped for this example check.

Warden assets come from the Warden project. Its license is included in LICENSE. Phaser 3.90.0 is bundled with its license in PHASER-LICENSE.md.
