# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Canonical OS and software identities shared by every Ops Advisory domain.

An identity is the public product release a review is about. It is also the
cache key, so equivalent inputs must normalize to the same identity while
distinct package builds, channels, editions and support plans stay distinct.
"""

from __future__ import annotations

import json
import re
from typing import Any

IDENTITY_FIELDS = (
    "kind", "product", "version", "vendor", "platform", "edition", "channel", "architecture", "support_plan",
)
KINDS = frozenset({"os", "software"})

# Only names known to denote the same product. Unknown products are accepted
# when the caller states their kind.
_PRODUCT_NAMES: dict[str, tuple[str, str]] = {
    "ubuntu": ("os", "Ubuntu"), "ubuntu linux": ("os", "Ubuntu"),
    "debian": ("os", "Debian"), "debian gnu/linux": ("os", "Debian"),
    "centos linux": ("os", "CentOS Linux"), "centos stream": ("os", "CentOS Stream"),
    "redhat": ("os", "Red Hat Enterprise Linux"), "red hat": ("os", "Red Hat Enterprise Linux"),
    "rhel": ("os", "Red Hat Enterprise Linux"), "red hat enterprise linux": ("os", "Red Hat Enterprise Linux"),
    "rocky": ("os", "Rocky Linux"), "rocky linux": ("os", "Rocky Linux"),
    "almalinux": ("os", "AlmaLinux"), "alma linux": ("os", "AlmaLinux"),
    "oracle linux": ("os", "Oracle Linux"), "ol": ("os", "Oracle Linux"),
    "sles": ("os", "SUSE Linux Enterprise Server"), "suse linux enterprise server": ("os", "SUSE Linux Enterprise Server"),
    "opensuse leap": ("os", "openSUSE Leap"),
    "openeuler": ("os", "openEuler"),
    "windows": ("os", "Windows"), "windows 10": ("os", "Windows 10"), "windows 11": ("os", "Windows 11"),
    "windows server": ("os", "Windows Server"),
    "mysql": ("software", "MySQL Server"), "mysql server": ("software", "MySQL Server"),
    "mariadb": ("software", "MariaDB"),
    "postgresql": ("software", "PostgreSQL"), "postgres": ("software", "PostgreSQL"),
    "nginx": ("software", "nginx"), "openssl": ("software", "OpenSSL"),
    "redis": ("software", "Redis"), "apache tomcat": ("software", "Apache Tomcat"), "tomcat": ("software", "Apache Tomcat"),
    "spring boot": ("software", "Spring Boot"), "springboot": ("software", "Spring Boot"),
    "oracle jdk": ("software", "Oracle JDK"), "openjdk": ("software", "OpenJDK"),
    "python": ("software", "Python"), "node.js": ("software", "Node.js"),
    "nodejs": ("software", "Node.js"), "kubernetes": ("software", "Kubernetes"),
}
_ARCHITECTURES: dict[str, str] = {
    "x86_64": "x86_64", "x86-64": "x86_64", "amd64": "x86_64", "x64": "x86_64",
    "arm64": "arm64", "aarch64": "arm64", "arm64v8": "arm64",
    "x86": "x86", "i386": "x86", "i686": "x86",
    "ppc64le": "ppc64le", "s390x": "s390x",
}
_UBUNTU_LTS = frozenset({"6.06", "8.04", "10.04", "12.04", "14.04", "16.04", "18.04", "20.04", "22.04", "24.04", "26.04"})
_LABEL = re.compile(r"(.+?)\s+([vV]?\d\S*)(?:\s+(LTS))?", re.IGNORECASE)


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty string")
    return " ".join(value.split())


def _from_label(label: str) -> dict[str, str]:
    match = _LABEL.fullmatch(label.strip())
    if not match:
        raise ValueError("Expected a product name followed by its version")
    product, version, suffix = match.groups()
    item = {"product": product, "version": version}
    if suffix:
        item["edition"] = "LTS"
    return item


def _canonical_platform(value: str) -> str:
    """Return ``"<Product> <version>"`` for a known OS platform, else the trimmed text."""
    try:
        identity = normalize_identity(_from_label(value))
    except ValueError:
        return value
    if identity.get("kind") != "os":
        return value
    return f"{identity['product']} {identity['version']}"


def normalize_identity(item: str | dict[str, Any]) -> dict[str, str]:
    """Resolve an inventory label or structured fields to a canonical identity.

    Raises:
        ValueError: The item is not a recognizable product release; unknown
            products need an explicit ``kind`` and ambiguous CentOS releases a
            qualified product name.
    """
    if isinstance(item, str):
        item = _from_label(item)
    if not isinstance(item, dict) or set(item) - set(IDENTITY_FIELDS):
        raise ValueError("Invalid product identity fields")
    identity = {key: _text(value) for key, value in item.items()}
    if not {"product", "version"} <= identity.keys():
        raise ValueError("A product and version are required")
    name = identity["product"].casefold()
    known = _PRODUCT_NAMES.get(name)
    if name == "centos":
        if not re.fullmatch(r"[2-7](?:\.\d+)*", identity["version"]):
            raise ValueError("Specify CentOS Linux or CentOS Stream for this version")
        known = ("os", "CentOS Linux")
    if known:
        kind, product = known
        if identity.get("kind", kind).casefold() != kind:
            raise ValueError("The supplied kind conflicts with the product name")
        identity.update(kind=kind, product=product)
        if product == "Ubuntu" and ".".join(identity["version"].split(".")[:2]) in _UBUNTU_LTS:
            if identity.setdefault("edition", "LTS").casefold() == "lts":
                identity["edition"] = "LTS"
        if product in {"MySQL Server", "Oracle JDK"} and "platform" not in identity:
            identity.setdefault("vendor", "Oracle")
    identity["kind"] = identity.get("kind", "").casefold()
    if identity["kind"] not in KINDS:
        raise ValueError("Unknown product type; specify kind as os or software")
    if identity["kind"] == "software" and "platform" in identity:
        identity["platform"] = _canonical_platform(identity["platform"])
    if "architecture" in identity:
        identity["architecture"] = _ARCHITECTURES.get(identity["architecture"].casefold(), identity["architecture"])
    return identity


def identity_key(identity: dict[str, str]) -> str:
    """Return the canonical cache key of a normalized identity.

    OS names, vendors, platforms, architectures and support plans compare
    case-insensitively; software product names and package builds can be
    case-sensitive.
    """
    key = dict(identity)
    folded = ("vendor", "platform", "architecture", "support_plan") + (("product",) if key["kind"] == "os" else ())
    for field in folded:
        if field in key:
            key[field] = key[field].casefold()
    return json.dumps(key, sort_keys=True, ensure_ascii=False)
