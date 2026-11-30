"""Guard rails: fail the build if anyone adds a write path to the bridge."""
import re
from pathlib import Path

import pytest

from bridge.sources.mapping import rows_to_batch
from bridge.sources.sql_source import check_query

BRIDGE = Path(__file__).resolve().parent.parent / "bridge"

# OPC UA write/call APIs, HTTP verbs that change data, file mutations.
FORBIDDEN = [
    r"\.write_value\(", r"\.write_values\(", r"\.write_attribute", r"\.set_value\(", r"\.set_attribute\(",
    r"\.call_method\(", r"\.call\(", r"add_nodes", r"delete_nodes", r"history_update",
    r"\.put\(", r"\.patch\(", r"\.delete\(", r"method\s*=",
    r"\.unlink\(", r"\.rename\(", r"\.replace\(\s*[\"'/]", r"os\.remove", r"shutil\.", r"open\([^)]*[\"'][wa]b?\+?[\"']",
]


def source_files():
    return [p for p in BRIDGE.rglob("*.py")]


@pytest.mark.parametrize("path", source_files(), ids=lambda p: p.name)
def test_no_write_calls(path):
    text = path.read_text()
    if path.name == "bridge.py":
        # the only outbound POST allowed is to the plant map ingest endpoint
        assert text.count("client.post(") == 1 and "/api/ingest" in text
    else:
        assert "post(" not in text
    for pat in FORBIDDEN:
        assert not re.search(pat, text), f"{path.name} contains forbidden call {pat}"


@pytest.mark.parametrize("q", [
    "UPDATE machines SET x=1", "SELECT 1; DROP TABLE x", "select * into new_t from t",
    "EXEC sp_who", "WITH a AS (SELECT 1) DELETE FROM t",
])
def test_sql_guard_rejects_writes(q):
    with pytest.raises(ValueError):
        check_query(q)


def test_sql_guard_allows_select():
    assert check_query(" SELECT machine, status FROM dbo.vw_plantmap; ").startswith("SELECT")


def test_mapping_wide_and_inventory():
    b = rows_to_batch([{"Machine": "Press 7", "State": "2", "Cycle": "31.4"}], {
        "asset_field": "Machine", "metrics": {"status": "State", "cycle_time_s": "Cycle"},
        "asset_rename": {"Press 7": "IMM-07"}, "value_maps": {"status": {"2": "down"}}})
    assert {"asset": "IMM-07", "metric": "status", "value": "down"} in b.readings
    assert {"asset": "IMM-07", "metric": "cycle_time_s", "value": 31.4} in b.readings
    inv = rows_to_batch([{"part": "P1", "location": "RACK-A", "qty": "12"}], {"kind": "inventory"})
    assert inv.inventory == [{"part": "P1", "location": "RACK-A", "qty": 12.0}]
