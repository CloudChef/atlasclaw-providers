# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Shared standards library: storage location and rule-pack compilation."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import threading

from pathlib import Path
from types import SimpleNamespace

import pytest
pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True
pytestmark = pytest.mark.asyncio
from core_db_test_support import LazyCoreDB

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import batch_audit  # noqa: E402
import standards_service  # noqa: E402


async def test_snapshot_thread_cancellation_joins_worker_before_propagating() -> None:
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def blocking_failure() -> None:
        entered.set()
        release.wait()
        finished.set()
        raise OSError("snapshot worker failed")

    task = asyncio.create_task(standards_service._snapshot_thread(blocking_failure))
    assert await asyncio.to_thread(entered.wait, 3)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()


async def _create_excel(host: SimpleNamespace, standard_id: str, file_name: str, *, kind_status: str | None = None) -> dict:
    from openpyxl import Workbook

    directory = standards_service.standard_dir(host, standard_id)
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "original.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "仪器"
    sheet.append(["序号", "设备编号", "校准日期"])
    sheet.append([1, "0007", "2026-01-02"])
    workbook.save(source)
    record = await standards_service.create_standard(
        host, standard_id=standard_id, file_name=file_name, file_path=source,
        extension=".xlsx", size=source.stat().st_size,
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(), pages=None, uploader="alice",
    )
    if kind_status:
        await standards_service.update_standard(host, standard_id, status=kind_status)
    return record

RULE_DOC = """
# 客户审核要求

| 规则ID | 模块 | 检查项 | 不通过条件 | 建议等级 | 取证位置 |
| --- | --- | --- | --- | --- | --- |
| X01 | 客户要求 | 温度曲线 | 未附试验箱温度曲线原始记录 | B | 试验记录页 |
| X02 | 客户要求 | 分包实验室 | 有分包但未注明分包实验室名称和资质 | B | 声明页 |
"""


def _host(tmp_path: Path) -> SimpleNamespace:
    data_dir = tmp_path / "workspace" / ".provider-data" / "audit-report" / "default" / "alice"
    data_dir.mkdir(parents=True, exist_ok=True)
    host = SimpleNamespace(data_dir=str(data_dir), shared_data_dir=data_dir.parents[1] / "_shared",
                           user=SimpleNamespace(user_id="alice", tenant_id="default", is_admin=True))
    context = SimpleNamespace(host=host, user_id="alice", effective_role_ids=(),
        allowed_operations=("@provider_user", "library.manage", "library.tags.manage", "library.access.manage"),
        is_admin=True)
    host.db = LazyCoreDB(context)
    return host


def _legacy_builtin_pack() -> dict:
    bundled = json.loads(
        (standards_service.skill_root() / "rules" / "builtin" / "rules.json").read_text(encoding="utf-8")
    )
    bundled["version"] = "1.0.0"
    bundled["title"] = "Legacy 19-rule built-in"
    bundled["rules"] = bundled["rules"][:19]
    bundled.pop("compiled_from", None)
    return bundled


def _file_tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


async def _create(host: SimpleNamespace, standard_id: str = "std-1") -> dict:
    directory = standards_service.standard_dir(host, standard_id)
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "original.md"
    source.write_text(RULE_DOC, encoding="utf-8")
    return await standards_service.create_standard(
        host,
        standard_id=standard_id,
        file_name="客户审核要求.md",
        file_path=source,
        extension=".md",
        size=source.stat().st_size,
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        pages=None,
        uploader="alice",
    )


async def _create_rule_doc(
    host: SimpleNamespace, standard_id: str = "audit-rules", content: str = RULE_DOC,
) -> dict:
    directory = standards_service.standard_dir(host, standard_id)
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "original.md"
    source.write_text(content, encoding="utf-8")
    return await standards_service.create_standard(
        host,
        standard_id=standard_id,
        file_name="授权审核规则.md",
        file_path=source,
        extension=".md",
        size=source.stat().st_size,
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        pages=None,
        uploader="alice",
        material_type="audit_rules",
    )


async def test_shared_root_is_outside_the_user_directory(tmp_path: Path) -> None:
    host = _host(tmp_path)

    shared = standards_service.shared_root(host)
    rules = standards_service.rules_root(host)

    assert "_shared" in shared.parts
    assert "alice" not in shared.parts
    assert "default" not in shared.parts
    assert rules.parent == shared


async def test_configured_shared_root_contains_standards_and_builtin_rules(tmp_path: Path) -> None:
    host = _host(tmp_path)
    configured = tmp_path / "configured-standards"
    host.config = {"standards_dir": str(configured)}

    assert standards_service.shared_root(host) == configured
    standard = standards_service.standard_dir(host, "shared-id")
    assert standard == configured / "standards" / "shared-id"
    config_path = standards_service.ensure_rules_config(host)
    rules = configured / "rules"
    assert config_path == rules / "config.json"
    payload = standards_service.read_json(config_path)
    builtin = Path(payload["builtin"])
    assert builtin == rules / "builtin" / "rules.json"
    assert builtin.is_file()


async def test_configured_builtin_is_not_overwritten(tmp_path: Path) -> None:
    host = _host(tmp_path)
    configured = tmp_path / "configured-standards"
    host.config = {"standards_dir": str(configured)}
    builtin = configured / "rules" / "builtin" / "rules.json"
    builtin.parent.mkdir(parents=True)
    builtin.write_text('{"rules":[],"custom":true}', encoding="utf-8")

    config_path = standards_service.ensure_rules_config(host)
    assert builtin.read_text(encoding="utf-8") == '{"rules":[],"custom":true}'
    assert Path(standards_service.read_json(config_path)["builtin"]) == builtin.resolve()


async def test_configured_library_repoints_bundled_builtin_without_losing_config(tmp_path: Path) -> None:
    host = _host(tmp_path)
    configured = tmp_path / "configured-standards"
    host.config = {"standards_dir": str(configured)}
    rules = configured / "rules"
    rules.mkdir(parents=True)
    bundled = standards_service.skill_root() / "rules" / "builtin" / "rules.json"
    config_path = rules / "config.json"
    standards_service.write_json(config_path, {
        "version": 1, "builtin": str(bundled.resolve()), "packs": ["packs/custom"],
        "allow_overrides": True,
    })

    standards_service.ensure_rules_config(host)

    updated = standards_service.read_json(config_path)
    assert Path(updated["builtin"]) == rules / "builtin" / "rules.json"
    assert updated["packs"] == ["packs/custom"]
    assert updated["allow_overrides"] is True
    assert (rules / "builtin" / "rules.json").is_file()


async def test_existing_shared_builtin_refresh_preserves_user_library_content(tmp_path: Path) -> None:
    host = _host(tmp_path)
    configured = tmp_path / "configured-standards"
    host.config = {"standards_dir": str(configured)}
    rules = configured / "rules"
    builtin_dir = rules / "builtin"
    builtin_dir.mkdir(parents=True)
    (builtin_dir / "rules.json").write_text(
        json.dumps(_legacy_builtin_pack(), ensure_ascii=False), encoding="utf-8"
    )
    (builtin_dir / "rules.md").write_text("legacy bundled reference", encoding="utf-8")
    (builtin_dir / "source").mkdir()
    (builtin_dir / "source" / "old-source.xlsx").write_bytes(b"old bundled source")

    custom_pack = rules / "packs" / "customer-upload"
    custom_pack.mkdir(parents=True)
    (custom_pack / "pack.json").write_text(json.dumps({
        "pack": "customer-upload", "version": "1.0.0", "status": "active",
        "rules": [{"id": "X01", "title": "Customer rule", "severity": "B", "fail_when": "x"}],
    }), encoding="utf-8")
    config_path = rules / "config.json"
    standards_service.write_json(config_path, {
        "version": 1,
        "builtin": str((builtin_dir / "rules.json").resolve()),
        "packs": ["packs/customer-upload"],
        "allow_overrides": True,
        "customer_setting": "keep",
    })
    await _create_excel(host, "ledger-1", "设备台账.xlsx")
    preserved_config = config_path.read_bytes()
    preserved_packs = _file_tree(rules / "packs")
    preserved_standards = _file_tree(configured / "standards")

    config = standards_service.ensure_rules_config(host)

    shipped_builtin = standards_service.skill_root() / "rules" / "builtin"
    assert standards_service.read_json(builtin_dir / "rules.json") == standards_service.read_json(
        shipped_builtin / "rules.json"
    )
    assert len(standards_service.read_json(builtin_dir / "rules.json")["rules"]) == 46
    assert (builtin_dir / "rules.md").read_bytes() == (shipped_builtin / "rules.md").read_bytes()
    assert (builtin_dir / "source" / "AI报告审核规则_final.xlsx").read_bytes() == (
        shipped_builtin / "source" / "AI报告审核规则_final.xlsx"
    ).read_bytes()
    assert Path(standards_service.read_json(config)["builtin"]) == (builtin_dir / "rules.json").resolve()
    assert config_path.read_bytes() == preserved_config
    assert _file_tree(rules / "packs") == preserved_packs
    assert _file_tree(configured / "standards") == preserved_standards
    loaded, _labels = standards_service.load_audit_rules(host)
    assert [rule.rule_id for rule in loaded][:46] == [f"R{number:02d}" for number in range(1, 47)]
    assert "X01" in {rule.rule_id for rule in loaded}


async def test_refresh_changes_new_snapshots_but_keeps_historical_rules_pinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _host(tmp_path)
    record = await _create_rule_doc(host, "rules", RULE_DOC)
    historical = await standards_service.snapshot_audit_library(
        host, tmp_path / "run-old", standard_ids=["rules"]
    )
    historical_pack_path = historical["rules_dir"] / "selected" / "pack.json"
    historical_bytes = historical_pack_path.read_bytes()
    updated_content = RULE_DOC.replace("未附试验箱温度曲线原始记录", "未附新版温度曲线原始记录")
    source = Path(record["file_path"])
    source.write_text(updated_content, encoding="utf-8")
    await standards_service.update_standard(
        host, "rules", sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        size=source.stat().st_size,
    )
    current = await standards_service.snapshot_audit_library(
        host, tmp_path / "run-new", standard_ids=["rules"]
    )
    current_pack = json.loads((current["rules_dir"] / "selected" / "pack.json").read_text(encoding="utf-8"))

    assert "未附试验箱温度曲线原始记录" in historical_bytes.decode("utf-8")
    assert "未附新版温度曲线原始记录" not in historical_bytes.decode("utf-8")
    assert "未附新版温度曲线原始记录" in current_pack["rules"][0]["fail_when"]
    assert historical_pack_path.read_bytes() == historical_bytes


async def test_configured_library_preserves_custom_builtin_pointer(tmp_path: Path) -> None:
    host = _host(tmp_path)
    configured = tmp_path / "configured-standards"
    host.config = {"standards_dir": str(configured)}
    rules = configured / "rules"
    rules.mkdir(parents=True)
    custom = tmp_path / "external-custom-rules.json"
    custom.write_text('{"rules":[],"custom":true}', encoding="utf-8")
    config_path = rules / "config.json"
    standards_service.write_json(config_path, {"version": 1, "builtin": str(custom), "packs": []})

    standards_service.ensure_rules_config(host)

    assert standards_service.read_json(config_path)["builtin"] == str(custom)
    assert (rules / "builtin" / "rules.json").is_file()


async def test_new_shared_material_starts_uploaded_with_separate_read_state(tmp_path: Path) -> None:
    host = _host(tmp_path)
    record = await _create(host)
    assert record["status"] == standards_service.STATUS_UPLOADED
    assert record["read_status"] == standards_service.READ_READING
    assert record["kind"] == "supplement"


async def test_legacy_compile_process_has_no_fixed_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Process:
        returncode = 0

        async def communicate(self):
            return b"completed", None

    process = Process()

    async def create_process(*_args, **_kwargs):
        return process

    async def forbidden_wait_for(*_args, **_kwargs):
        raise AssertionError("legacy compile process must not add a fixed deadline")

    monkeypatch.setattr(standards_service.asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(standards_service.asyncio, "wait_for", forbidden_wait_for)
    code, output = await standards_service._run(["synthetic"], cwd=tmp_path)

    assert code == 0 and output == "completed"


async def test_legacy_compile_process_cancellation_still_kills_child(monkeypatch: pytest.MonkeyPatch,
                                                               tmp_path: Path) -> None:
    class Process:
        returncode = None
        calls = 0
        killed = False

        async def communicate(self):
            self.calls += 1
            if self.calls == 1:
                raise asyncio.CancelledError()
            return b"", None

        def kill(self):
            self.killed = True
            self.returncode = -9

    process = Process()

    async def create_process(*_args, **_kwargs):
        return process

    monkeypatch.setattr(standards_service.asyncio, "create_subprocess_exec", create_process)
    with pytest.raises(asyncio.CancelledError):
        await standards_service._run(["synthetic"], cwd=tmp_path)
    assert process.killed and process.calls == 2


async def test_compile_standard_activates_rule_pack(tmp_path: Path) -> None:
    host = _host(tmp_path)
    await _create(host)

    await standards_service.compile_standard(host, "std-1")

    record = await standards_service.get_standard(host, "std-1")
    assert record is not None
    assert record["status"] == "active", record.get("error_message")
    assert record["rules"] == 2
    assert record["pack"]

    config = json.loads((standards_service.rules_root(host) / "config.json").read_text(encoding="utf-8"))
    assert config["packs"] == [f"packs/{record['pack']}"]

    rules, packs = batch_audit.load_rule_set(ROOT / "skills" / "audit-report", rules_dir=standards_service.rules_root(host))
    ids = [rule.rule_id for rule in rules]
    assert "R01" in ids and "X01" in ids and "X02" in ids
    assert len(ids) == 48
    assert any(pack.startswith(record["pack"]) for pack in packs)


async def test_compile_keeps_activated_pack_when_record_update_fails(tmp_path: Path, monkeypatch) -> None:
    host = _host(tmp_path)
    await _create(host)
    original_update = standards_service.update_standard

    def fail_activation(host_arg, standard_id, **fields):
        if fields.get("status") == standards_service.STATUS_ACTIVE:
            raise OSError("record update failed")
        return original_update(host_arg, standard_id, **fields)

    monkeypatch.setattr(standards_service, "update_standard", fail_activation)
    with pytest.raises(OSError, match="record update failed"):
        await standards_service.compile_standard(host, "std-1")

    config = standards_service.read_json(standards_service.rules_root(host) / "config.json")
    assert len(config["packs"]) == 1
    pack_path = standards_service.rules_root(host) / config["packs"][0] / "pack.json"
    assert pack_path.is_file()
    assert standards_service.read_json(pack_path)["status"] == standards_service.STATUS_ACTIVE


async def test_delete_standard_tombstones_record_and_deactivates_but_retains_pack_bytes(tmp_path: Path) -> None:
    host = _host(tmp_path)
    await _create(host)
    await standards_service.compile_standard(host, "std-1")
    pack = (await standards_service.get_standard(host, "std-1"))["pack"]

    assert await standards_service.delete_standard(host, "std-1") is True

    config = json.loads((standards_service.rules_root(host) / "config.json").read_text(encoding="utf-8"))
    assert config["packs"] == []
    assert (standards_service.rules_root(host) / "packs" / pack / "pack.json").is_file()
    assert await standards_service.list_standards(host) == []


async def test_same_name_standards_keep_independent_packs(tmp_path: Path) -> None:
    host = _host(tmp_path)
    await _create(host, "std-1")
    second = await _create(host, "std-2")
    Path(second["file_path"]).write_text(RULE_DOC.replace("X01", "X03").replace("X02", "X04"), encoding="utf-8")

    async def compile_both() -> None:
        await asyncio.gather(*(standards_service.compile_standard(host, key) for key in ("std-1", "std-2")))

    await compile_both()
    first = await standards_service.get_standard(host, "std-1")
    second = await standards_service.get_standard(host, "std-2")
    assert first["status"] == second["status"] == "active"
    assert first["pack"] != second["pack"]
    assert await standards_service.delete_standard(host, "std-1")
    rules, _ = batch_audit.load_rule_set(ROOT / "skills" / "audit-report", rules_dir=standards_service.rules_root(host))
    ids = {rule.rule_id for rule in rules}
    assert {"X03", "X04"} <= ids
    assert not {"X01", "X02"} & ids


async def test_failed_recompile_and_legacy_reference_preserve_active_pack(tmp_path: Path) -> None:
    host = _host(tmp_path)
    first = await _create(host, "std-1")
    await standards_service.compile_standard(host, "std-1")
    pack = (await standards_service.get_standard(host, "std-1"))["pack"]

    Path(first["file_path"]).write_text("# No rules", encoding="utf-8")
    await standards_service.compile_standard(host, "std-1")
    first = await standards_service.get_standard(host, "std-1")
    assert first["status"] == "failed"
    assert first["pack"] == pack
    assert "X01" in {rule.rule_id for rule in standards_service.load_audit_rules(host)[0]}

    await _create(host, "legacy")
    await standards_service.update_standard(host, "legacy", status="active", pack=pack)
    assert await standards_service.delete_standard(host, "std-1")
    assert "X01" in {rule.rule_id for rule in standards_service.load_audit_rules(host)[0]}
    assert await standards_service.delete_standard(host, "legacy")
    assert "X01" not in {rule.rule_id for rule in standards_service.load_audit_rules(host)[0]}


async def test_unparsable_document_is_reported_as_failed(tmp_path: Path) -> None:
    host = _host(tmp_path)
    directory = standards_service.standard_dir(host, "std-bad")
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "original.md"
    source.write_text("# 普通标准\n\n这里没有任何规则表。", encoding="utf-8")
    await standards_service.create_standard(
        host,
        standard_id="std-bad",
        file_name="普通标准.md",
        file_path=source,
        extension=".md",
        size=source.stat().st_size,
        sha256="0" * 64,
        pages=None,
        uploader="alice",
    )

    await standards_service.compile_standard(host, "std-bad")

    record = await standards_service.get_standard(host, "std-bad")
    assert record["status"] == "failed"
    assert record["error_message"]
    assert record["pack"] == ""


async def test_material_classification_and_prepare_excel_are_independent_of_compile_status(tmp_path: Path) -> None:
    host = _host(tmp_path)
    record = await _create_excel(host, "excel-1", "检测标准与设备台账.xlsx", kind_status="failed")
    await standards_service.update_standard(host, "excel-1", material_type="equipment_ledger")

    assert standards_service.classify_material("检测标准与设备台账.xlsx") == "ledger"
    assert standards_service.classify_material("客户检测标准.xlsx") == "standard"
    assert standards_service.classify_material("随附照片.xlsx") == "supplement"
    assert record["read_status"] == "reading"
    read_record = await standards_service.prepare_standard(host, "excel-1")
    assert read_record["status"] == "failed"  # Legacy compile failure is kept separate.
    assert read_record["read_status"] == "ready"
    assert read_record["kind"] == "ledger"
    assert read_record["read_characters"] > 0
    from audit_materials import read_material

    positions = read_material(Path(record["file_path"]))["source_position"]
    assert [item["row"] for item in positions if "row" in item] == [1, 2]
    assert {"sheet": "仪器", "excel_structure_present": True} in positions
    assert read_record["source_position_count"] == len(positions)


async def test_prepare_standard_keeps_event_loop_responsive_while_library_lock_is_held(tmp_path: Path) -> None:
    host = _host(tmp_path)
    await _create_excel(host, "locked", "检测标准台账.xlsx")
    entered = threading.Event()
    release = threading.Event()
    heartbeat_ticks = [0]
    ticks_when_released = [0]

    def hold_lock() -> None:
        with standards_service._LIBRARY_LOCK:
            entered.set()
            release.wait(1)
            ticks_when_released[0] = heartbeat_ticks[0]

    holder = threading.Thread(target=hold_lock)
    holder.start()
    assert entered.wait(1)

    async def exercise() -> None:
        async def heartbeat() -> None:
            while heartbeat_ticks[0] < 3:
                heartbeat_ticks[0] += 1
                await asyncio.sleep(0)
            release.set()

        await asyncio.gather(standards_service.prepare_standard(host, "locked"), heartbeat())

    try:
        await exercise()
    finally:
        release.set()
        holder.join(timeout=2)

    assert ticks_when_released[0] >= 3


async def test_snapshot_includes_old_failed_and_duplicate_names_without_overwrite(tmp_path: Path) -> None:
    host = _host(tmp_path)
    first = await _create_excel(host, "legacy-failed", "检测标准台账.xlsx", kind_status="failed")
    second = await _create_excel(host, "another-id", "检测标准台账.xlsx", kind_status="failed")
    await standards_service.update_standard(host, "legacy-failed", material_type="equipment_ledger")
    await standards_service.update_standard(host, "another-id", material_type="equipment_ledger")
    await _create_rule_doc(host, "audit-rules")
    # Emulate a pre-read-state record that failed historical rule compilation.
    legacy_record = await standards_service.get_standard(host, "legacy-failed")
    legacy_record.pop("read_status", None)
    legacy_record.pop("read_error", None)
    standards_service.write_json(standards_service.standard_dir(host, "legacy-failed") / "standard.json", legacy_record)

    destination = tmp_path / "runs" / "attempt-1"
    snapshot = await standards_service.snapshot_audit_library(
        host, destination, standard_ids=["another-id", "audit-rules", "legacy-failed"]
    )

    assert [item["reference_id"] for item in snapshot["materials"]] == ["M01", "M02", "M03"]
    assert [item["standard_id"] for item in snapshot["materials"]] == ["another-id", "audit-rules", "legacy-failed"]
    assert snapshot["material_paths"][0].name == snapshot["material_paths"][2].name == "检测标准台账.xlsx"
    assert snapshot["material_paths"][0] != snapshot["material_paths"][2]
    assert all(path.is_file() for path in snapshot["material_paths"])
    assert snapshot["materials"][0]["kind"] == "ledger"
    assert snapshot["rules_dir"].is_dir()
    private_config = json.loads((snapshot["rules_dir"] / "config.json").read_text(encoding="utf-8"))
    assert private_config["builtin"] is None
    assert private_config["selection_mode"] == "authorized_documents"

    # The attempt snapshot remains usable when shared records are deleted later.
    assert await standards_service.delete_standard(host, "legacy-failed")
    assert all(path.is_file() for path in snapshot["material_paths"])
    from audit_materials import read_material
    assert all(read_material(path)["sha256"] == item["sha256"]
               for path, item in zip(snapshot["material_paths"], snapshot["materials"]))
    assert snapshot["materials"][2]["sha256"] == first["sha256"]
    assert snapshot["materials"][0]["sha256"] == second["sha256"]
    assert json.loads((destination / "audit-library-snapshot.json").read_text(encoding="utf-8"))["materials"][0]["reference_id"] == "M01"


async def test_snapshot_rejects_missing_or_hash_changed_shared_material(tmp_path: Path) -> None:
    host = _host(tmp_path)
    record = await _create_excel(host, "changed", "设备台账.xlsx")
    await _create_rule_doc(host, "audit-rules")
    Path(record["file_path"]).write_bytes(b"changed after upload")

    try:
        await standards_service.snapshot_audit_library(
            host, tmp_path / "run", standard_ids=["audit-rules", "changed"]
        )
    except ValueError as exc:
        assert "hash differs" in str(exc)
    else:
        raise AssertionError("changed shared source must fail the snapshot")


async def test_v1_index_does_not_rescan_json_created_after_migration(tmp_path: Path) -> None:
    host = _host(tmp_path)
    await _create_excel(host, "valid", "有效台账.xlsx")
    await _create_rule_doc(host, "audit-rules")
    invalid_dir = standards_service.standard_dir(host, "broken-record")
    invalid_dir.mkdir(parents=True, exist_ok=True)
    (invalid_dir / "standard.json").write_text("{bad json", encoding="utf-8")

    snapshot = await standards_service.snapshot_audit_library(
        host, tmp_path / "run", standard_ids=["audit-rules", "valid"]
    )
    identifiers = [item["standard_id"] for item in snapshot["manifest"]["materials"]]
    assert identifiers == ["audit-rules", "valid"]
    assert "broken-record" not in identifiers


async def test_snapshot_copies_enabled_rule_pack_without_mutating_shared_config(tmp_path: Path) -> None:
    host = _host(tmp_path)
    await _create(host, "compiled")
    await standards_service.compile_standard(host, "compiled")
    await _create_rule_doc(host, "audit-rules")
    shared_config = json.loads((standards_service.rules_root(host) / "config.json").read_text(encoding="utf-8"))

    snapshot = await standards_service.snapshot_audit_library(
        host, tmp_path / "run-private", standard_ids=["audit-rules"]
    )

    private_config = json.loads((snapshot["rules_dir"] / "config.json").read_text(encoding="utf-8"))
    assert all(not Path(entry).is_absolute() for entry in private_config["packs"])
    selected_pack = json.loads((snapshot["rules_dir"] / "selected" / "pack.json").read_text(encoding="utf-8"))
    assert selected_pack["selection_mode"] == "authorized_documents"
    assert selected_pack["rules"][0]["source_rule_id"] == "X01"
    assert json.loads((standards_service.rules_root(host) / "config.json").read_text(encoding="utf-8")) == shared_config

    assert await standards_service.delete_standard(host, "compiled")
    assert (snapshot["rules_dir"] / "selected" / "pack.json").is_file()


async def test_prepare_bad_excel_sets_read_failed_without_changing_compile_fields(tmp_path: Path) -> None:
    host = _host(tmp_path)
    directory = standards_service.standard_dir(host, "bad-xlsx")
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "broken.xlsx"
    source.write_bytes(b"not an xlsx")
    record = await standards_service.create_standard(
        host, standard_id="bad-xlsx", file_name="坏台账.xlsx", file_path=source,
        extension=".xlsx", size=source.stat().st_size,
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(), pages=None, uploader="alice",
    )

    result = await standards_service.prepare_standard(host, "bad-xlsx")

    assert result["read_status"] == "failed"
    assert result["read_error"]
    assert result["status"] == record["status"]
