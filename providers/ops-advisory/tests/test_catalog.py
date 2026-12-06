# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Identity normalization and cache keys shared by all domains."""

import pytest

from ops_advisory.catalog import identity_key, normalize_identity


@pytest.mark.parametrize("label, expected", [
    ("Ubuntu 22.04", {"kind": "os", "product": "Ubuntu", "version": "22.04", "edition": "LTS"}),
    ("Centos 7.9", {"kind": "os", "product": "CentOS Linux", "version": "7.9"}),
    ("RHEL 9.8", {"kind": "os", "product": "Red Hat Enterprise Linux", "version": "9.8"}),
    ("MySQL 5.6", {"kind": "software", "product": "MySQL Server", "version": "5.6", "vendor": "Oracle"}),
])
def test_labels_resolve_to_canonical_identities(label, expected):
    assert normalize_identity(label) == expected


def test_equivalent_inputs_share_a_key_and_distinct_builds_do_not():
    assert identity_key(normalize_identity("Redhat 9.8")) == identity_key(normalize_identity("RHEL 9.8"))
    plain = normalize_identity({"product": "Redhat", "version": "9.8"})
    premium = normalize_identity({"product": "Redhat", "version": "9.8", "support_plan": "Premium"})
    assert identity_key(plain) != identity_key(premium)
    assert identity_key(premium) == identity_key({**premium, "support_plan": "PREMIUM"})


def test_software_platform_is_canonical():
    first = normalize_identity({"kind": "software", "product": "OpenSSL", "version": "3.0.2-0ubuntu1.15",
                                "platform": "ubuntu 22.04 LTS"})
    second = normalize_identity({"kind": "software", "product": "openssl", "version": "3.0.2-0ubuntu1.15",
                                 "platform": "Ubuntu 22.04"})
    assert first["platform"] == "Ubuntu 22.04"
    assert identity_key(first) == identity_key(second)
    custom = normalize_identity({"kind": "software", "product": "app", "version": "1", "platform": "Custom OS"})
    assert custom["platform"] == "Custom OS"


def test_architecture_aliases_and_common_products_normalize():
    x64 = normalize_identity({"product": "RHEL", "version": "9.4", "architecture": "AMD64"})
    x86_64 = normalize_identity({"product": "Redhat", "version": "9.4", "architecture": "X86_64"})
    arm = normalize_identity({"product": "RHEL", "version": "9.4", "architecture": "aarch64"})
    assert x64["architecture"] == "x86_64" and identity_key(x64) == identity_key(x86_64)
    assert arm["architecture"] == "arm64" and identity_key(arm) != identity_key(x64)
    assert normalize_identity("SpringBoot 2.7") == {"kind": "software", "product": "Spring Boot", "version": "2.7"}
    assert normalize_identity("Oracle JDK 8") == {
        "kind": "software", "product": "Oracle JDK", "version": "8", "vendor": "Oracle",
    }
    assert normalize_identity("Windows 10 22H2") == {"kind": "os", "product": "Windows 10", "version": "22H2"}


@pytest.mark.parametrize("item", [
    "CentOS 8",
    "no version here",
    {"product": "UnknownThing", "version": "1.0"},
    {"product": "Ubuntu", "version": "22.04", "kind": "software"},
    {"product": "nginx", "version": "1.24", "hostname": "web-1"},
])
def test_invalid_identities_are_rejected(item):
    with pytest.raises(ValueError):
        normalize_identity(item)
