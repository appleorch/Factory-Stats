# How live data gets in without putting plant systems at risk

**Short version:** data only flows one way, out of CMS, FunnelCloud and the OPC server and into the plant map. Nothing in this project can write to those systems. That holds even if the code has a bug, because the accounts it uses don't have write permission at all.

## Who touches what

```
  Plant network (OT)                         |   Office network         
                                             |
  OPC server  --read-only user-->  +--------+|
  CMS DB      --read-only views--> | BRIDGE ||--HTTPS POST (one port)-->  PLANT MAP SERVER  -->  office browsers
  FunnelCloud --read-only token--> +--------+|                              (its own SQLite DB)
  CSV exports --read-only share--/           |
```

| Component | Holds credentials for plant systems? | Can write to plant systems? | Accepts inbound connections? |
|---|---|---|---|
| **Bridge** (`bridge/`) | Yes, read-only accounts only | No: read-only accounts, and no write code | No. It opens no ports |
| **Plant map server** (`server/`) | No | No: it has no addresses or credentials for them | Yes, from browsers and from the bridge |
| **Claude / AI** | No | No | n/a |

**About Claude:** Claude wrote this code, but it doesn't run in your plant and it never connects to anything there. Your team reviews the code, installs it on your own machines and runs it. No data from the plant is sent to Claude or Anthropic.

## Five layers of protection, strongest first

1. **Read-only accounts at the source (the real guarantee).** Ask each system owner for an account that can only read:
   - **OPC server:** create an OPC UA user (for example `plantmap_ro`) whose role grants Browse and Read only. Deny Write, Call (methods) and HistoryUpdate. KEPServerEX, Ignition, Matrikon and most other servers support per-user or per-group tag permissions.
   - **CMS database:** have the DBA create a few views, such as `vw_plantmap_machines` and `vw_plantmap_inventory`, and a SQL login that can only `SELECT` from those views. It has no access to the base tables.
   - **FunnelCloud:** ask the vendor for an API token with read-only scope, or have FunnelCloud email or export a scheduled report to a folder.
   - **Exports:** if a system can export CSV on a schedule, write the exports to a share where the bridge account has read permission only.

   With these accounts in place, a bug in the bridge can at worst send wrong numbers to the map. It can't change anything in CMS, FunnelCloud or the OPC server.

2. **The bridge has no write code.** Each source only has a `poll()` method that reads:
   - The OPC source only calls `read_values()` on an allowlist of tags in the config file. It doesn't browse the address space or write tags.
   - The HTTP source only implements `GET`, and the method can't be changed in config.
   - The SQL source opens ODBC with `readonly=True` and refuses any query that isn't a single `SELECT` or `WITH` statement.
   - The file source opens files read-only and never moves, renames or deletes them.
   - `tests/test_bridge_readonly.py` scans the bridge source and fails the build if anyone adds a write, method call, `PUT`, `PATCH`, `DELETE` or file deletion.

3. **One-way network path.** The bridge only makes outbound HTTPS requests to the plant map. Firewall rules:
   - Allow bridge host to OPC server, CMS DB and FunnelCloud (read ports only).
   - Allow bridge host to the plant map server on 443 or 8080.
   - Allow office PCs to the plant map server only.
   - **Deny** everything from the plant map server or the office network to the OT network.

   If you need a hard guarantee for the OT network, put the bridge on the OT side and the plant map on the office side, with only the outbound HTTPS rule between them. Some plants use a hardware data diode here.

4. **The plant map validates everything it receives.** `/api/ingest` needs a secret key. It checks every value against limits on size, type and range, rejects timestamps in the future and logs each batch (`/api/ingest/log`). Bad data is rejected and reported back to the bridge. It's never passed on anywhere.

5. **Dry run before going live.** Run the bridge with `--dry-run --once` to print exactly what it would send, without sending anything. Do this with IT or the system owners watching before you turn it on for real.

## Rollout checklist

- [ ] Read-only OPC user created and tested (try to write a tag with it from UaExpert, and confirm the write is refused)
- [ ] CMS SQL login can `SELECT` from the views only (try an `UPDATE`, and confirm it's refused)
- [ ] FunnelCloud token confirmed read-only with the vendor, or export to a folder set up
- [ ] Bridge config reviewed: the tag list contains only tags you want shown
- [ ] `python -m bridge.bridge --config bridge/config.yaml --dry-run --once` output checked
- [ ] Firewall: bridge to plant map allowed, office network to OT denied
- [ ] `PLANTMAP_INGEST_KEY`, `PLANTMAP_ADMIN_PIN` and `PLANTMAP_PLANNER_PIN` set to long random values and stored somewhere safe
- [ ] Bridge runs as a service under its own low-privilege Windows or Linux account
