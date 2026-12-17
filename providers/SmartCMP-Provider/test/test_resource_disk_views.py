"""Regression tests for SmartCMP VM disk summary and per-disk detail views (CC-164292)."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

from smartcmp_provider.domain.resource_views import build_resource_detail_view


def _section_rows(detail, title: str) -> dict[str, str]:
    for section in detail.sections:
        if section.title == title:
            return dict(section.rows)
    return {}


def test_build_resource_detail_view_recognizes_snake_case_disk_summary_and_exts_storage() -> None:
    """Reproduce CC-164292 ac136imfs01 payload from PATCH /nodes/{id}/view."""

    payload = {
        "id": "c32d5c21-e689-4358-8f45-c9d46e4f914a",
        "name": "ac136imfs01",
        "status": "started",
        "osDescription": "Red Hat Enterprise Linux 9.7 (Plow)",
        "exts": {
            "storage": 100,
            "customProperty": {
                "cpu": 2,
                "memoryInGB": 4.0,
                "disk_total_num": 1,
                "disk_total_size": 107374182400,
                "diskProvisionMode": "thin",
                "host_name": "Compute-mr4pk9",
                "imageName": "Red Hat Enterprise Linux 9 (64 位)",
                "ip": "192.168.24.248",
                "externalId": "vm-74731",
            },
        },
    }

    detail = build_resource_detail_view(
        "c32d5c21-e689-4358-8f45-c9d46e4f914a",
        payload,
    )

    assert detail.disk_count == "1"
    assert detail.disk_capacity_gb == "100"
    assert detail.disk_breakdown_available is False
    assert "per-disk breakdown" in detail.disk_note

    basic = _section_rows(detail, "Basic Information")
    assert basic["OS Hostname"] == "Compute-mr4pk9"

    attrs = _section_rows(detail, "Attributes")
    assert attrs["Disk Count"] == "1"
    assert attrs["Disk Capacity (GB)"] == "100"
    assert attrs["Disk Provision Mode"] == "thin"

    assert len(detail.disks) == 1
    assert detail.disks[0].name == "Aggregate Summary (1 disk)"
    assert detail.disks[0].mode == "thin"
    assert detail.disks[0].size_gb == "100"


def test_build_resource_detail_view_supports_custom_property_only_or_exts_storage_only() -> None:
    """Ensure either exts.customProperty.disk_total_size or exts.storage resolves capacity."""

    only_custom = build_resource_detail_view(
        "vm-1",
        {
            "id": "vm-1",
            "name": "vm-custom-only",
            "exts": {
                "customProperty": {
                    "disk_total_num": 2,
                    "disk_total_size": 322122547200,
                }
            },
        },
    )
    assert only_custom.disk_count == "2"
    assert only_custom.disk_capacity_gb == "300"
    assert only_custom.disk_breakdown_available is False
    assert len(only_custom.disks) == 1
    assert only_custom.disks[0].name == "Aggregate Summary (2 disks)"
    assert only_custom.disks[0].size_gb == "300"

    only_exts_storage = build_resource_detail_view(
        "vm-2",
        {
            "id": "vm-2",
            "name": "vm-exts-storage-only",
            "exts": {
                "storage": 80,
            },
        },
    )
    assert only_exts_storage.disk_count == ""
    assert only_exts_storage.disk_capacity_gb == "80"
    assert only_exts_storage.disk_breakdown_available is False
    assert len(only_exts_storage.disks) == 1
    assert only_exts_storage.disks[0].name == "Aggregate Summary"
    assert only_exts_storage.disks[0].size_gb == "80"


def test_build_resource_detail_view_preserves_explicit_per_disk_rows() -> None:
    """When explicit disk rows are present, mark disk_breakdown_available=True."""

    detail = build_resource_detail_view(
        "vm-explicit",
        {
            "id": "vm-explicit",
            "name": "vm-explicit",
            "disks": [
                {
                    "name": "System Disk",
                    "disk_type": "SSD",
                    "provision_mode": "thin",
                    "disk_size": 107374182400,
                },
                {
                    "name": "Data Disk 1",
                    "diskType": "SSD",
                    "diskProvisionMode": "thick",
                    "sizeGB": 200,
                },
            ],
        },
    )

    assert detail.disk_breakdown_available is True
    assert detail.disk_note == ""
    assert detail.disk_count == "2"
    assert detail.disk_capacity_gb == "300"
    assert [(d.name, d.type, d.mode, d.size_gb) for d in detail.disks] == [
        ("System Disk", "SSD", "thin", "100"),
        ("Data Disk 1", "SSD", "thick", "200"),
    ]


def test_assistant_context_projects_normalized_disk_gb_and_count() -> None:
    """Ensure host page context normalizes byte disk_total_size to GB instead of raw bytes."""

    resolve_path = (
        Path(__file__).resolve().parents[1] / "assistant_context" / "resolve.py"
    )
    spec = importlib.util.spec_from_file_location("test_cc164292_resolve", resolve_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    attrs = module._project_resource_attributes(
        {
            "id": "c32d5c21-e689-4358-8f45-c9d46e4f914a",
            "name": "ac136imfs01",
            "exts": {
                "storage": 100,
                "customProperty": {
                    "cpu": 2,
                    "memoryInGB": 4.0,
                    "disk_total_num": 1,
                    "disk_total_size": 107374182400,
                    "host_name": "Compute-mr4pk9",
                },
            },
        }
    )

    assert attrs["hostname"] == "Compute-mr4pk9"
    assert attrs["memory_gb"] == "4"
    assert attrs["disk_count"] == "1"
    assert attrs["disk_total_size_gb"] == "100"
    assert asyncio is not None
