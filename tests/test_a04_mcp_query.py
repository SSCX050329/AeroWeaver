"""A04 只读查询内核与 MCP 工具契约测试。

覆盖任务书 7 个必测用例：单实体版本区分、分组全量、回执心跳开关、
未知实体/请求、合法空分组、Token 鉴权、真实 raw 目录。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import a04_query_service, mcp_server

FIXTURE = Path(__file__).parent / "fixtures" / "a04_offline_sample.json"
RUN_ID = "20261217T062035.317336Z_eec0cea5"
REQUEST_ID = "a168a3d3-7d3a-420f-880c-4ce3e3a995b7"
TOKEN = "tok_ext_agent"
DENIED_TOKEN = "tok_denied"


@pytest.fixture(autouse=True)
def fixture_mode(monkeypatch):
    """除专门测 raw 的用例，其余默认加载离线夹具。"""
    monkeypatch.setenv("AEROWEAVER_A04_FIXTURE", str(FIXTURE))
    monkeypatch.delenv("AEROWEAVER_A04_RAW_ROOT", raising=False)
    monkeypatch.delenv("AEROWEAVER_A04_TOKENS", raising=False)
    monkeypatch.setattr(a04_query_service, "_SERVICE", None)
    monkeypatch.setattr(a04_query_service, "_SERVICE_CONFIG", None)
    yield


def _entity(version: str, entity_id: str = "UAV_7") -> dict:
    return a04_query_service.query_entity_state(
        RUN_ID, entity_id=entity_id, version=version, token=TOKEN,
    )


def test_single_entity_version_contract():
    v1 = _entity("v1")
    v2 = _entity("v2")

    assert v1["ok"] is True and v1["code"] == "OK"
    assert v2["ok"] is True and v2["code"] == "OK"
    assert v1["version"] == "v1" and v2["version"] == "v2"
    assert v1["sim_time_s"] == 58.8
    assert v2["sim_time_s"] == 450.0
    assert v1["data"]["lat_deg"] != v2["data"]["lat_deg"]
    numeric = _entity("450")
    removed_version = _entity("v3")
    assert numeric["code"] == "OK" and numeric["sim_time_s"] == 450.0
    assert removed_version["code"] == "UNKNOWN_ENTITY"
    assert v1["units"] == {"alt": "m", "speed": "m/s", "angle": "deg"}
    assert v1["source_ref"] == {"file": "raw/telemetry.csv", "record_seq": 133}
    assert v2["source_ref"] == {"file": "raw/telemetry.csv", "record_seq": 4945}
    assert v1["data"] == {
        "entity_id": "UAV_7",
        "group_id": "STRIKER",
        "lat_deg": pytest.approx(v1["data"]["lat_deg"]),
        "lon_deg": pytest.approx(v1["data"]["lon_deg"]),
        "alt_m": pytest.approx(v1["data"]["alt_m"]),
        "speed_mps": pytest.approx(v1["data"]["speed_mps"]),
    }


def test_group_returns_all_members_and_empty_group_is_distinct():
    red = a04_query_service.query_entity_state(
        RUN_ID, group_id="RED_IADS", version="latest", token=TOKEN,
    )
    army = a04_query_service.query_entity_state(
        RUN_ID, group_id="AR_GROUP", version="latest", token=TOKEN,
    )
    lower_group = a04_query_service.query_entity_state(
        RUN_ID, group_id="red_iads", version="latest", token=TOKEN,
    )
    empty = a04_query_service.query_entity_state(
        RUN_ID, group_id="DESTROYED_RED", version="v1", token=TOKEN,
    )

    assert red["code"] == "OK"
    assert {item["entity_id"] for item in red["data"]} == {"R_G01", "R_F01", "R_C01", "R_S01", "R_S02"}
    assert all(item["group_id"] == "RED_IADS" for item in red["data"])
    assert army["code"] == "OK"
    assert len(army["data"]) == 5
    assert lower_group["code"] == "OK"
    assert len(lower_group["data"]) == 5
    assert empty["ok"] is True and empty["code"] == "EMPTY_RESULT"
    assert empty["data"] == []
    assert "message" in empty


def test_receipt_filters_heartbeat_and_keeps_terminal_status():
    default = a04_query_service.query_request_receipt(
        RUN_ID, REQUEST_ID, False, TOKEN,
    )
    with_hb = a04_query_service.query_request_receipt(
        RUN_ID, REQUEST_ID, True, TOKEN,
    )

    assert default["code"] == "OK"
    assert default["status"] == "APPLIED"
    assert default["effective_sim_time_s"] == 61.7290099999971
    assert default["reason"] == "temporary_route_applied"
    assert default["source_ref"] == {"file": "raw/events.jsonl", "record_seq": 150}
    assert all(item["status"] != "LEASE_RENEWED" for item in default["history"])
    assert any(item["status"] == "LEASE_RENEWED" for item in with_hb["history"])
    assert len(with_hb["history"]) == len(default["history"]) + 1
    # 终态不会因为后来出现 RECEIVED 而退回 RECEIVED。
    assert default["history"][-1]["status"] == "RECEIVED"
    assert default["status"] == "APPLIED"


@pytest.mark.parametrize(
    "call",
    [
        lambda: a04_query_service.query_entity_state(RUN_ID, "UAV_7", token=""),
        lambda: a04_query_service.query_entity_state(RUN_ID, "UAV_7", token=DENIED_TOKEN),
        lambda: a04_query_service.query_request_receipt(RUN_ID, REQUEST_ID, token=""),
        lambda: a04_query_service.sim_get_status(RUN_ID, token=DENIED_TOKEN),
    ],
)
def test_missing_or_invalid_token_is_unauthorized(call, caplog):
    caplog.set_level(logging.WARNING, logger=a04_query_service.__name__)
    result = call()
    assert result["ok"] is False
    assert result["code"] == "UNAUTHORIZED"
    assert "[MCP][DENY]" in caplog.text


def test_unknown_entity_request_group_and_version(caplog):
    caplog.set_level(logging.WARNING, logger=a04_query_service.__name__)
    unknown_entity = a04_query_service.query_entity_state(
        RUN_ID, entity_id="UAV_99", token=TOKEN,
    )
    unknown_request = a04_query_service.query_request_receipt(
        RUN_ID, "request-does-not-exist", token=TOKEN,
    )
    unknown_group = a04_query_service.query_entity_state(
        RUN_ID, group_id="NO_SUCH_GROUP", token=TOKEN,
    )
    unknown_version = a04_query_service.query_entity_state(
        RUN_ID, entity_id="UAV_7", version="v99", token=TOKEN,
    )

    for result in (unknown_entity, unknown_request, unknown_group, unknown_version):
        assert result["code"] == "UNKNOWN_ENTITY"
        assert result["data"] is None
        assert result["ok"] is False


def test_selector_validation():
    both = a04_query_service.query_entity_state(
        RUN_ID, entity_id="UAV_7", group_id="STRIKER", token=TOKEN,
    )
    neither = a04_query_service.query_entity_state(RUN_ID, token=TOKEN)
    assert both["code"] == "UNKNOWN_ENTITY"
    assert neither["code"] == "UNKNOWN_ENTITY"


def test_sim_status_offline_fixture():
    result = a04_query_service.sim_get_status(RUN_ID, TOKEN)
    assert result["ok"] is True
    assert result["code"] == "OK"
    assert result["sim_time_s"] == 450.0
    assert result["sim_rate"] == 4.0
    assert result["ended"] is False
    assert result["alive"] is False
    assert result["mission_id"] == "fixture-mission-a04"
    assert result["mission_phase"] == "executing"
    assert result["mission_active"] is True


def test_sim_status_fixture_default_when_no_live_adapter(monkeypatch):
    from adapters import adapter_manager

    monkeypatch.setattr(adapter_manager, "get_primary_adapter", lambda: None)
    result = a04_query_service.sim_get_status(token=TOKEN)
    assert result["ok"] is True
    assert result["sim_time_s"] == 450.0
    assert result["mission_id"] == "fixture-mission-a04"


def test_live_status_uses_state_and_adapter(monkeypatch):
    import app.state as state_module
    from adapters import adapter_manager

    snapshot = {"sim": {"sim_time_s": 123.4, "sim_rate": 4.0, "ended": False}}
    adapter = SimpleNamespace(
        sim_alive=lambda: True,
        mission=SimpleNamespace(mission_id="live-mission", phase="executing"),
    )
    monkeypatch.setattr(state_module, "state", SimpleNamespace(get_world_snapshot=lambda: snapshot))
    monkeypatch.setattr(adapter_manager, "get_primary_adapter", lambda: adapter)

    service = a04_query_service.A04QueryService(valid_tokens={TOKEN})
    result = service.sim_get_status(token=TOKEN)
    assert result["ok"] is True
    assert result["sim_time_s"] == 123.4
    assert result["sim_rate"] == 4.0
    assert result["ended"] is False
    assert result["alive"] is True
    assert result["mission_id"] == "live-mission"
    assert result["mission_phase"] == "executing"
    assert result["mission_active"] is True


def test_live_entity_group_and_receipt(monkeypatch):
    from app.state import state as app_state
    from sead import doctrine

    current_run_id = "20261223T100000.000000Z_live001"
    robot_position = doctrine.to_display(24.3, 121.12, 5000.0)
    red_position = doctrine.to_display(24.32, 121.15, 0.0)
    snapshot = {
        "robots": {
            "UAV_2": {
                "position": doctrine.to_display(24.31, 121.13, 7000.0),
                "speed_mps": 280.0, "alive": True, "role": "arm",
            },
            "UAV_7": {
                "position": robot_position,
                "speed_mps": 190.0, "alive": True, "role": "striker",
            },
        },
        "targets": [
            {"target_id": "R_G01", "position": red_position, "status": "alive"},
            {"target_id": "R_S01", "position": red_position, "status": "alive"},
        ],
        "sim": {"sim_time_s": 321.5, "sim_rate": 4.0, "ended": False},
    }
    bridge_state = SimpleNamespace(
        events=[
            {"kind": "control_result", "schema": a04_query_service.CONTROL_RESULT_SCHEMA,
             "command_id": "live-request", "seq": "1", "status": "RECEIVED", "sim_time_s": 320.0},
            {"kind": "control_result", "schema": a04_query_service.CONTROL_RESULT_SCHEMA,
             "command_id": "live-request", "seq": "2", "status": "LEASE_RENEWED", "sim_time_s": 320.5},
            {"kind": "control_result", "schema": a04_query_service.CONTROL_RESULT_SCHEMA,
             "command_id": "live-request", "seq": "3", "status": "APPLIED", "sim_time_s": 321.0},
        ],
        last_results={},
    )
    adapter = SimpleNamespace(
        sim_alive=lambda: True,
        mission=SimpleNamespace(mission_id="live-mission", phase="executing"),
        _recorder=SimpleNamespace(run_dir=str(Path("results") / "afsim_runs" / current_run_id)),
        _bridge=SimpleNamespace(state=bridge_state),
    )
    monkeypatch.setattr(app_state, "get_world_snapshot", lambda: snapshot)
    from adapters import adapter_manager

    monkeypatch.setattr(adapter_manager, "get_primary_adapter", lambda: adapter)

    service = a04_query_service.A04QueryService(valid_tokens={TOKEN})
    live = service.query_entity_state("live", entity_id="UAV_7", token=TOKEN)
    current = service.query_entity_state(
        current_run_id, entity_id="UAV_7", version="latest", token=TOKEN,
    )
    group = service.query_entity_state("live", group_id="AR_GROUP", token=TOKEN)
    red = service.query_entity_state("live", group_id="RED_IADS", token=TOKEN)
    status = service.sim_get_status("live", token=TOKEN)
    receipt = service.query_request_receipt(
        "live", "live-request", include_heartbeat=False, token=TOKEN,
    )
    receipt_with_heartbeat = service.query_request_receipt(
        current_run_id, "live-request", include_heartbeat=True, token=TOKEN,
    )

    assert live["code"] == "OK"
    assert live["version"] == "latest"
    assert live["sim_time_s"] == 321.5
    assert live["data"]["lat_deg"] == pytest.approx(24.3)
    assert live["data"]["lon_deg"] == pytest.approx(121.12)
    assert live["data"]["alt_m"] == pytest.approx(5000.0)
    assert live["data"]["speed_mps"] == pytest.approx(190.0)
    assert "source_ref" not in live
    assert current["code"] == "OK" and current["sim_time_s"] == 321.5
    assert group["code"] == "OK" and [row["entity_id"] for row in group["data"]] == ["UAV_2"]
    assert red["code"] == "OK"
    assert {row["entity_id"] for row in red["data"]} == {"R_G01", "R_S01"}
    assert status["code"] == "OK"
    assert status["sim_time_s"] == 321.5
    assert status["mission_id"] == "live-mission"
    assert receipt["code"] == "OK"
    assert receipt["status"] == "APPLIED"
    assert [row["status"] for row in receipt["history"]] == ["RECEIVED", "APPLIED"]
    assert "source_ref" not in receipt
    assert [row["status"] for row in receipt_with_heartbeat["history"]] == [
        "RECEIVED", "LEASE_RENEWED", "APPLIED",
    ]


def test_kernel_mcp_contract_parity():
    direct = a04_query_service.query_entity_state(
        RUN_ID, entity_id="UAV_7", version="v1", token=TOKEN,
    )
    via_mcp = mcp_server.query_entity_state(
        RUN_ID, entity_id="UAV_7", version="v1", token=TOKEN,
    )
    assert direct == via_mcp
    assert direct["code"] == "OK"


def test_mcp_protocol_registers_a04_tools():
    import anyio
    from mcp.shared.memory import create_connected_server_and_client_session

    async def _run():
        async with create_connected_server_and_client_session(mcp_server.mcp._mcp_server) as client:
            listing = await client.list_tools()
            names = {tool.name for tool in listing.tools}
            assert {"query_entity_state", "query_request_receipt", "sim_get_status"} <= names
            call = await client.call_tool(
                "query_entity_state",
                {"run_id": RUN_ID, "entity_id": "UAV_7", "version": "v1", "token": TOKEN},
            )
            return call

    call = anyio.run(_run)
    assert not getattr(call, "isError", False)
    content = "\n".join(str(getattr(block, "text", "")) for block in call.content)
    assert "UAV_7" in content and '"code": "OK"' in content


def test_batch_client_injects_a04_token_for_legacy_callers(monkeypatch):
    import importlib.util

    import anyio

    script = Path(__file__).resolve().parents[1] / "scripts" / "experiments" / "batch_runner_mcp.py"
    spec = importlib.util.spec_from_file_location("batch_runner_mcp_a04_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("AEROWEAVER_A04_TOKEN", TOKEN)

    class Session:
        seen: dict | None = None

        async def call_tool(self, name, arguments):
            self.seen = {"name": name, "arguments": dict(arguments)}
            return SimpleNamespace(isError=False, structuredContent={"ok": True})

    session = Session()

    async def _run():
        return await module.call_tool(session, "sim_get_status")

    result = anyio.run(_run)
    assert result == {"ok": True}
    assert session.seen == {"name": "sim_get_status", "arguments": {"token": TOKEN}}


def test_raw_active_manifest_refreshes_new_frames(tmp_path):
    raw = tmp_path / "live" / "raw"
    raw.mkdir(parents=True)
    manifest = {
        "run_id": "live-run",
        "mission_id": "live-mission",
        "status": "recording",
        "telemetry_frames": 1,
        "last_sim_time_s": 58.8,
        "files": {"files_closed": False, "telemetry_csv": "telemetry.csv", "events_jsonl": "events.jsonl"},
    }
    manifest_path = raw / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    header = (
        "record_seq,run_id,sim_time_s,frame_seq,sim_rate,platform_name,"
        "lat_deg,lon_deg,alt_m,speed_mps\n"
    )
    telemetry_path = raw / "telemetry.csv"
    telemetry_path.write_text(
        header
        + "1,live-run,58.8,0,4.0,B_TRK1,24.0,120.0,5000.0,200.0\n",
        encoding="utf-8",
    )
    (raw / "events.jsonl").write_text("", encoding="utf-8")
    service = a04_query_service.A04QueryService(raw_root=raw, valid_tokens={TOKEN})

    first = service.query_entity_state("live-run", entity_id="UAV_7", version="latest", token=TOKEN)
    assert first["code"] == "OK"
    assert first["sim_time_s"] == 58.8

    # 模拟活跃录制：文件追加新帧，manifest 更新计数与 closed 状态。
    with telemetry_path.open("a", encoding="utf-8") as handle:
        handle.write("2,live-run,450.0,1,4.0,B_TRK1,24.5,120.5,5001.0,190.0\n")
    manifest.update({
        "status": "closed",
        "telemetry_frames": 2,
        "last_sim_time_s": 450.0,
        "files": {"files_closed": True, "telemetry_csv": "telemetry.csv", "events_jsonl": "events.jsonl"},
    })
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    second = service.query_entity_state("live-run", entity_id="UAV_7", version="latest", token=TOKEN)
    assert second["code"] == "OK"
    assert second["sim_time_s"] == 450.0
    assert second["data"]["lat_deg"] == 24.5
    sim = service.sim_get_status("live-run", token=TOKEN)
    assert sim["sim_time_s"] == 450.0
    assert sim["ended"] is True


def test_raw_source_contract(tmp_path, monkeypatch):
    raw = tmp_path / "round_01" / "raw"
    raw.mkdir(parents=True)
    manifest = {
        "run_id": "raw-test-run",
        "mission_id": "raw-test-mission",
        "status": "closed",
        "telemetry_frames": 2,
        "last_sim_time_s": 450.0,
        "files": {
            "files_closed": True,
            "telemetry_csv": "telemetry.csv",
            "events_jsonl": "events.jsonl",
        },
    }
    (raw / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    header = (
        "record_seq,run_id,sim_time_s,frame_seq,sim_rate,platform_name,"
        "lat_deg,lon_deg,alt_m,speed_mps,heading_deg\n"
    )
    telemetry = [
        (10, 58.8, 0, "B_AR-UAV1", 24.0, 120.0, 500.0, 200.0),
        (11, 58.8, 0, "B_TRK1", 24.1, 120.1, 5001.0, 201.0),
        (12, 58.8, 0, "R_C01", 24.2, 120.2, 700.0, 0.0),
        (20, 450.0, 1, "B_AR-UAV1", 24.3, 120.3, 500.0, 195.0),
        (21, 450.0, 1, "B_TRK1", 24.4, 120.4, 5010.0, 190.0),
        (22, 450.0, 1, "R_C01", 24.5, 120.5, 700.0, 0.0),
    ]
    lines = [header]
    for record_seq, sim_time, frame_seq, platform, lat, lon, alt, speed in telemetry:
        lines.append(
            f"{record_seq},raw-test-run,{sim_time},{frame_seq},4.0,{platform},"
            f"{lat},{lon},{alt},{speed},90.0\n"
        )
    (raw / "telemetry.csv").write_text("".join(lines), encoding="utf-8")

    raw_events = [
        {"record_seq": 100, "schema": "aei.afsim.control_result.v1",
         "payload": {"command_id": "req-raw", "seq": 0, "status": "RECEIVED", "sim_time_s": 60.0, "reason": "command_received"}},
        {"record_seq": 101, "schema": "aei.afsim.control_result.v1",
         "payload": {"command_id": "req-raw", "seq": 1, "status": "APPLIED", "sim_time_s": 61.0, "reason": "temporary_route_applied"}},
        {"record_seq": 102, "schema": "aei.afsim.control_result.v1",
         "payload": {"command_id": "req-raw", "seq": 2, "status": "RECEIVED", "sim_time_s": 62.0, "reason": "command_received"}},
        {"record_seq": 103, "schema": "aei.afsim.control_result.v1",
         "payload": {"command_id": "req-raw", "seq": 3, "status": "LEASE_RENEWED", "sim_time_s": 63.0, "reason": "lease_renewed"}},
    ]
    (raw / "events.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in raw_events),
        encoding="utf-8",
    )
    (raw / "mission_state.jsonl").write_text(
        json.dumps({"type": "meta", "sim_rate": 4.0}) + "\n"
        + json.dumps({"type": "snapshot", "phase": "complete"}) + "\n",
        encoding="utf-8",
    )

    monkeypatch.delenv("AEROWEAVER_A04_FIXTURE", raising=False)
    monkeypatch.setenv("AEROWEAVER_A04_RAW_ROOT", str(raw))
    monkeypatch.setenv("AEROWEAVER_A04_TOKENS", TOKEN)

    v1 = a04_query_service.query_entity_state(
        "raw-test-run", entity_id="UAV_7", version="v1", token=TOKEN,
    )
    latest = a04_query_service.query_entity_state(
        "raw-test-run", entity_id="UAV_7", version="latest", token=TOKEN,
    )
    t_nearest = a04_query_service.query_entity_state(
        "raw-test-run", entity_id="UAV_7", version="t=58.8", token=TOKEN,
    )
    numeric_time = a04_query_service.query_entity_state(
        "raw-test-run", entity_id="UAV_7", version="450", token=TOKEN,
    )
    group = a04_query_service.query_entity_state(
        "raw-test-run", group_id="AR_GROUP", version="v1", token=TOKEN,
    )
    receipt = a04_query_service.query_request_receipt("raw-test-run", "req-raw", token=TOKEN)
    sim = a04_query_service.sim_get_status("raw-test-run", token=TOKEN)

    assert v1["code"] == "OK"
    assert v1["sim_time_s"] == 58.8
    assert v1["data"]["lat_deg"] == 24.1
    assert latest["sim_time_s"] == 450.0
    assert latest["data"]["lat_deg"] == 24.4
    assert t_nearest["sim_time_s"] == 58.8
    assert numeric_time["code"] == "OK"
    assert numeric_time["sim_time_s"] == 450.0
    assert group["code"] == "OK"
    assert [item["entity_id"] for item in group["data"]] == ["UAV_2"]
    assert group["data"][0]["group_id"] == "AR_GROUP"
    assert receipt["status"] == "APPLIED"
    assert all(item["status"] != "LEASE_RENEWED" for item in receipt["history"])
    assert receipt["source_ref"] == {"file": "raw/events.jsonl", "record_seq": 101}
    assert sim["sim_time_s"] == 450.0
    assert sim["ended"] is True
    assert sim["alive"] is False
    assert sim["mission_phase"] == "complete"
    assert sim["mission_active"] is False
