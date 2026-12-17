"""Normalized SmartCMP resource detail views."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from smartcmp_provider.models.resources import (
    ResourceDetailView,
    ResourceDiskView,
    ResourceOperationView,
    ResourceSectionView,
)
from smartcmp_provider.domain.resource_actions import (
    available_resource_execution,
    available_resource_operations,
    normalize_operation_id,
)
from smartcmp_provider.domain.resource_normalization import (
    build_flat_resource_properties,
)


def build_resource_detail_view(
    resource_id: str,
    resource: dict[str, Any],
    *,
    category: str = "virtual-machines",
) -> ResourceDetailView:
    """Normalize raw SmartCMP resource detail into an adapter-neutral view."""

    properties = build_flat_resource_properties(
        {
            "data": resource,
            "resource": resource,
            "details": resource,
        }
    )
    name = str(
        first_present_for_keys(
            properties,
            ("name", "nameZh", "displayName", "instanceName", "externalName"),
        )
    )
    status = str(
        first_present_for_keys(
            properties,
            ("status", "powerState", "phase", "state"),
        )
    )
    cpu = normalize_cpu_count(properties)
    memory_gb = normalize_memory_gb(properties)
    explicit_disks = extract_explicit_disk_entries(resource)
    disk_breakdown_available = bool(explicit_disks)
    disk_count = normalize_disk_count(properties)
    if not disk_count and explicit_disks:
        disk_count = str(len(explicit_disks))
    disk_capacity_gb = normalize_storage_gb(properties)
    if not disk_capacity_gb and explicit_disks:
        explicit_sizes = [
            parse_number(item.size_gb) for item in explicit_disks if item.size_gb
        ]
        if explicit_sizes and all(item is not None for item in explicit_sizes):
            disk_capacity_gb = format_decimal(
                sum(item for item in explicit_sizes if item is not None)
            )
    disks = (
        explicit_disks
        if explicit_disks
        else extract_disk_entries(resource, properties)
    )
    disk_note = (
        "Only aggregate disk count and total capacity are returned by the resource view; "
        "per-disk breakdown (system vs. data disk) is unavailable."
        if not disk_breakdown_available and (disk_count or disk_capacity_gb)
        else ""
    )
    sections: list[ResourceSectionView] = []
    _add_section(
        sections,
        "Basic Information",
        [
            ("Name", name),
            (
                "OS Hostname",
                first_present_for_keys(
                    properties,
                    (
                        "hostName",
                        "hostname",
                        "fqdn",
                        "host_name",
                        "externalHostname",
                        "external_hostname",
                    ),
                ),
            ),
            (
                "Operating System",
                first_present_for_keys(
                    properties,
                    ("osDescription", "os", "osType", "guestOsFullName"),
                ),
            ),
            ("Image", first_present_for_keys(properties, ("imageName",))),
            ("SSH Port", first_present_for_keys(properties, ("sshPort",))),
            (
                "Last Started At",
                first_present_for_keys(properties, ("lastStartedDate",)),
            ),
        ],
    )
    _add_section(
        sections,
        "Attributes",
        [
            ("Cloud Resource Name", name),
            (
                "Cloud Resource ID",
                first_present_for_keys(properties, ("externalId", "id")),
            ),
            ("CPU", cpu),
            ("Memory (GB)", memory_gb),
            ("Disk Count", disk_count),
            ("Disk Capacity (GB)", disk_capacity_gb),
            (
                "Disk Provision Mode",
                first_present_for_keys(
                    properties,
                    ("diskProvisionMode", "disk_provision_mode"),
                ),
            ),
            (
                "Host",
                first_present_for_keys(
                    properties,
                    ("host", "physicalHostName"),
                ),
            ),
        ],
    )
    _add_section(
        sections,
        "Service Information",
        [
            (
                "Application Stack Name",
                first_present_for_keys(properties, ("deploymentName",)),
            ),
            (
                "Deployed At",
                first_present_for_keys(
                    properties,
                    ("createdDate", "createdAt"),
                ),
            ),
            (
                "Lease Type",
                first_present_for_keys(properties, ("payType", "leaseType")),
            ),
            (
                "Expires At",
                first_present_for_keys(
                    properties,
                    ("lease", "expireAt", "expiryDate"),
                ),
            ),
            (
                "Retained Until",
                first_present_for_keys(
                    properties,
                    ("retentionAt", "retainUntil"),
                ),
            ),
        ],
    )
    _add_section(
        sections,
        "Organization Information",
        [
            (
                "Business Group",
                first_present_for_keys(properties, ("businessGroupName",)),
            ),
            (
                "Owner",
                first_present_for_keys(properties, ("ownerName", "ownerId")),
            ),
        ],
    )
    _add_section(
        sections,
        "Platform Information",
        [
            (
                "Platform Type",
                first_present_for_keys(
                    properties,
                    ("cloudEntryType", "cloudProvider", "platform"),
                ),
            ),
            (
                "Platform Entry",
                first_present_for_keys(properties, ("cloudEntryName",)),
            ),
            (
                "Resource Pool",
                first_present_for_keys(properties, ("resourceBundleName",)),
            ),
            (
                "vCenter Server",
                first_present_for_keys(
                    properties,
                    ("vcenterServer", "vcenterHost"),
                ),
            ),
            (
                "Folder",
                first_present_for_keys(
                    properties,
                    ("vcenterFolder", "folder"),
                ),
            ),
            (
                "Datastore",
                first_present_for_keys(
                    properties,
                    ("imageName", "datastoreName"),
                ),
            ),
            (
                "Storage Policy",
                first_present_for_keys(
                    properties,
                    ("storagePolicy", "diskPolicy"),
                ),
            ),
        ],
    )
    _add_section(
        sections,
        "Physical Host Information",
        [
            (
                "Host",
                first_present_for_keys(
                    properties,
                    ("physicalHost", "physicalHostName"),
                ),
            ),
            (
                "Vendor",
                first_present_for_keys(
                    properties,
                    ("physicalManufacturer", "vendor"),
                ),
            ),
            (
                "Model",
                first_present_for_keys(
                    properties,
                    ("physicalModel", "model"),
                ),
            ),
            (
                "CPU Cores",
                first_present_for_keys(
                    properties,
                    ("physicalCpuCores", "cpuCores"),
                ),
            ),
            (
                "CPU Model",
                first_present_for_keys(
                    properties,
                    ("physicalCpuType", "cpuModel"),
                ),
            ),
            (
                "CPU Usage",
                first_present_for_keys(
                    properties,
                    ("physicalCpuUsage", "cpuUsage"),
                ),
            ),
            (
                "Memory Usage",
                first_present_for_keys(
                    properties,
                    ("physicalMemoryUsage", "memoryUsage"),
                ),
            ),
        ],
    )
    _add_section(
        sections,
        "Resource Environment",
        [
            (
                "Cloud Platform Type",
                first_present_for_keys(
                    properties,
                    ("cloudEntryType", "cloudProvider", "platform"),
                ),
            ),
            (
                "Cloud Entry",
                first_present_for_keys(properties, ("cloudEntryName",)),
            ),
            (
                "Resource Pool",
                first_present_for_keys(properties, ("resourceBundleName",)),
            ),
        ],
    )
    return ResourceDetailView(
        resource_id=str(first_present(resource.get("id"), resource_id)),
        name=name or str(first_present(resource.get("id"), resource_id)),
        status=status,
        cpu=cpu,
        memory_gb=memory_gb,
        disk_count=disk_count,
        disk_capacity_gb=disk_capacity_gb,
        disk_breakdown_available=disk_breakdown_available,
        disk_note=disk_note,
        ip_addresses=tuple(normalize_ip_addresses(properties)),
        sections=tuple(sections),
        disks=tuple(disks),
        available_operations=available_resource_operations(
            str(first_present(resource.get("id"), resource_id)),
            category=category,
        ),
    )


def build_resource_operation_view(
    index: int,
    operation: dict[str, Any],
    *,
    resource_id: str,
    resource_category: str,
) -> ResourceOperationView:
    """Normalize one executable operation for every output adapter."""

    action_category = operation.get("actionCategory") or {}
    if isinstance(action_category, dict):
        category_name = str(action_category.get("name") or "")
    else:
        category_name = str(action_category or "")
    operation_id = normalize_operation_id(str(operation.get("id") or ""))
    name = str(operation.get("name") or "")
    name_zh = str(operation.get("nameZh") or "")
    if operation_id == "tear_down_in_resource":
        name = "Tear Down"
        name_zh = "删除"
    executable_action = available_resource_execution(
        resource_id,
        operation_id,
        category=resource_category,
    )
    return ResourceOperationView(
        index=index,
        id=operation_id,
        name=name,
        name_zh=name_zh,
        display_name=name_zh or name or operation_id,
        category=category_name,
        type=str(operation.get("type") or ""),
        support_batch_action=bool(operation.get("supportBatchAction")),
        support_scheduled_task=bool(
            operation.get("supportScheduledTask")
        ),
        available_operations=(executable_action,) if executable_action else (),
    )


def first_present(*values: Any) -> Any:
    """Return the first meaningful SmartCMP field value."""

    for value in values:
        if value not in (None, "", [], {}):
            return value
    return ""


def first_present_for_keys(
    properties: dict[str, Any],
    keys: Iterable[str],
) -> Any:
    """Return the first meaningful value among ordered property aliases."""

    return first_present(*(properties.get(key) for key in keys))


def parse_number(value: Any) -> float | None:
    """Parse a SmartCMP numeric field without guessing a unit."""

    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def format_decimal(value: float | None) -> str:
    """Render one normalized numeric value with at most two decimals."""

    if value is None:
        return ""
    rounded = round(value, 2)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


def normalize_memory_gb(properties: dict[str, Any]) -> str:
    """Normalize known SmartCMP memory aliases to GB."""

    parsed = parse_number(
        first_present_for_keys(properties, ("memoryInGB", "memoryGB"))
    )
    if parsed is not None:
        return format_decimal(parsed)
    parsed = parse_number(
        first_present_for_keys(
            properties,
            ("memoryInMB", "memoryMb", "memoryMB"),
        )
    )
    if parsed is not None:
        return format_decimal(parsed / 1024.0)
    parsed = parse_number(
        first_present_for_keys(properties, ("memory", "memorySize"))
    )
    if parsed is None:
        return ""
    return format_decimal(parsed / 1024.0 if parsed > 64 else parsed)


def normalize_cpu_count(properties: dict[str, Any]) -> str:
    """Normalize known SmartCMP CPU aliases."""

    return format_decimal(
        parse_number(
            first_present_for_keys(
                properties,
                ("cpus", "cpu", "vcpu", "numCpu", "cores"),
            )
        )
    )


_DISK_COUNT_KEYS = (
    "diskTotalNum",
    "disk_total_num",
    "diskNum",
    "disk_num",
    "diskCount",
    "disk_count",
)

_STORAGE_GB_KEYS = (
    "storageInGB",
    "storageInGb",
    "storage_in_gb",
    "storageGB",
    "storage_gb",
    "totalStorageInGB",
    "totalStorageInGb",
    "total_storage_in_gb",
    "serverStorageInGb",
    "server_storage_in_gb",
    "diskTotalSizeGb",
    "diskTotalSizeGB",
    "disk_total_size_gb",
)

_STORAGE_RAW_KEYS = (
    "diskTotalSize",
    "disk_total_size",
    "storage",
    "diskSize",
    "disk_size",
)


def normalize_disk_count(properties: dict[str, Any]) -> str:
    """Normalize known SmartCMP aggregate disk count aliases."""

    raw = first_present_for_keys(properties, _DISK_COUNT_KEYS)
    if raw in (None, "") or isinstance(raw, bool):
        return ""
    parsed = parse_number(raw)
    if parsed is not None:
        return format_decimal(parsed)
    return str(raw).strip()


def normalize_storage_gb(properties: dict[str, Any]) -> str:
    """Normalize known SmartCMP storage aliases to GB."""

    parsed_gb = parse_number(
        first_present_for_keys(properties, _STORAGE_GB_KEYS)
    )
    if parsed_gb is not None:
        return format_decimal(parsed_gb)

    parsed = parse_number(
        first_present_for_keys(properties, _STORAGE_RAW_KEYS)
    )
    if parsed is None:
        return ""
    if parsed > 100000:
        parsed /= 1024.0 * 1024.0 * 1024.0
    return format_decimal(parsed)


def normalize_ip_addresses(properties: dict[str, Any]) -> list[str]:
    """Collect stable, de-duplicated resource network addresses."""

    values = [
        str(properties.get(key))
        for key in (
            "ip",
            "ipAddress",
            "privateIp",
            "privateIpAddress",
            "publicIp",
            "publicIpAddress",
            "host",
        )
        if properties.get(key) not in (None, "")
    ]
    extra = properties.get("allNetworkAddresses")
    if isinstance(extra, list):
        values.extend(str(item) for item in extra if item not in (None, ""))
    elif isinstance(extra, str):
        values.extend(part.strip() for part in extra.split(",") if part.strip())
    return list(dict.fromkeys(values))


def extract_explicit_disk_entries(
    resource: dict[str, Any],
) -> list[ResourceDiskView]:
    """Extract explicit per-disk rows when SmartCMP returns a disk list."""

    nested_properties = resource.get("properties")
    nested_properties = (
        nested_properties if isinstance(nested_properties, dict) else {}
    )
    exts = resource.get("exts")
    exts = exts if isinstance(exts, dict) else {}
    for key in ("disks", "diskInfos", "diskInfoList", "diskList"):
        candidates = first_present(
            resource.get(key),
            nested_properties.get(key),
            exts.get(key),
        )
        if not isinstance(candidates, list):
            continue
        rows: list[ResourceDiskView] = []
        for index, item in enumerate(candidates, start=1):
            if not isinstance(item, dict):
                continue
            explicit_gb = first_present(
                item.get("sizeGB"),
                item.get("sizeGb"),
                item.get("size_gb"),
            )
            raw_size = first_present(
                explicit_gb,
                item.get("size"),
                item.get("diskSize"),
                item.get("disk_size"),
            )
            size_number = parse_number(raw_size)
            if size_number is not None:
                if explicit_gb not in (None, ""):
                    rendered_size = format_decimal(size_number)
                elif size_number > 100000:
                    rendered_size = format_decimal(
                        size_number / (1024.0 * 1024.0 * 1024.0)
                    )
                else:
                    rendered_size = format_decimal(size_number)
            else:
                rendered_size = str(first_present(raw_size, ""))
            rows.append(
                ResourceDiskView(
                    name=str(first_present(item.get("name"), f"Disk {index}")),
                    type=str(
                        first_present(
                            item.get("type"),
                            item.get("diskType"),
                            item.get("disk_type"),
                            "",
                        )
                    ),
                    mode=str(
                        first_present(
                            item.get("mode"),
                            item.get("provisionMode"),
                            item.get("provision_mode"),
                            item.get("diskProvisionMode"),
                            item.get("disk_provision_mode"),
                            "",
                        )
                    ),
                    size_gb=rendered_size,
                )
            )
        if rows:
            return rows
    return []


def extract_disk_entries(
    resource: dict[str, Any],
    properties: dict[str, Any],
) -> list[ResourceDiskView]:
    """Normalize explicit disk rows or a clearly labeled aggregate fallback."""

    explicit_rows = extract_explicit_disk_entries(resource)
    if explicit_rows:
        return explicit_rows

    storage_gb = normalize_storage_gb(properties)
    disk_count = normalize_disk_count(properties)
    parsed_count = parse_number(disk_count)
    if (not storage_gb and not disk_count) or (
        not storage_gb and parsed_count is not None and parsed_count <= 0
    ):
        return []
    if disk_count == "1":
        summary_name = "Aggregate Summary (1 disk)"
    elif disk_count:
        summary_name = f"Aggregate Summary ({disk_count} disks)"
    else:
        summary_name = "Aggregate Summary"
    return [
        ResourceDiskView(
            name=summary_name,
            type=str(
                first_present_for_keys(
                    properties,
                    ("diskPolicy", "storagePolicy"),
                )
            ),
            mode=str(
                first_present_for_keys(
                    properties,
                    ("diskProvisionMode", "disk_provision_mode"),
                )
            ),
            size_gb=storage_gb,
        )
    ]


def _add_section(
    sections: list[ResourceSectionView],
    title: str,
    rows: list[tuple[str, Any]],
) -> None:
    normalized = tuple(
        (label, str(value))
        for label, value in rows
        if value not in (None, "", [], {})
    )
    if normalized:
        sections.append(ResourceSectionView(title=title, rows=normalized))
