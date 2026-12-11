"""Deterministic finding identifier normalization for published audit reports."""

from __future__ import annotations

import re

FINDING_ID_PATTERN = r"F-(?:R\d{2,}-\d{4,}|\d+-\d+|\d+)"
FINDING_HEADING_RE = re.compile(
    rf"(?m)^###\s+({FINDING_ID_PATTERN})(?:\s+\[([ABC])\])?\s+([^\n]+)"
)
RULE_ID_RE = re.compile(r"[（(]\s*`?(R\d{2,})`?\s*[）)]\s*$")


def _explicit_candidate_mappings(markdown: str) -> tuple[dict[str, str], set[str]]:
    """Read explicit original-candidate to final-ID mappings from Markdown tables."""
    mappings: dict[str, str] = {}
    conflicts: set[str] = set()
    lines = markdown.splitlines()
    for index, line in enumerate(lines[:-1]):
        if not line.lstrip().startswith("|"):
            continue
        headers = [cell.strip() for cell in line.strip().strip("|").split("|")]
        original = next((i for i, value in enumerate(headers) if value in {"原候选", "原候选编号"}), None)
        final = next((i for i, value in enumerate(headers) if value in {"最终问题编号", "最终问题ID", "最终编号"}), None)
        if original is None or final is None:
            continue
        for row in lines[index + 2:]:
            if not row.lstrip().startswith("|"):
                break
            cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
            if max(original, final) >= len(cells):
                continue
            source_ids = re.findall(rf"(?<![A-Za-z0-9-])({FINDING_ID_PATTERN})(?![A-Za-z0-9-])", cells[original])
            target_ids = re.findall(rf"(?<![A-Za-z0-9-])({FINDING_ID_PATTERN})(?![A-Za-z0-9-])", cells[final])
            if len(source_ids) != 1 or len(target_ids) != 1:
                continue
            source, target = source_ids[0], target_ids[0]
            if source in mappings and mappings[source] != target:
                conflicts.add(source)
            else:
                mappings[source] = target
    return mappings, conflicts


def normalize_published_finding_ids(markdown: str, *, published_ids: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Map temporary finding IDs to stable per-rule IDs throughout a report.

    Returns:
        The rewritten report and warnings for IDs whose rule is missing or ambiguous.
    """
    headings = list(FINDING_HEADING_RE.finditer(markdown))
    mapping: dict[str, str] = {}
    counts: dict[str, int] = {}
    table_rules: dict[str, str] = {}
    table_conflicts: set[str] = set()
    table_order: list[str] = []
    headers: list[str] = []
    table_found = False
    for line in markdown.splitlines():
        if not line.lstrip().startswith("|"):
            if table_found:
                break
            headers = []
            continue
        cells = [cell.strip().strip("`*_ ") for cell in line.strip().strip("|").split("|")]
        if any(label in cells for label in ("FID", "问题编号", "问题ID", "序号/FID")) and any(
            label in cells for label in ("最终规则号", "规则号")
        ) and not table_found:
            table_found = True
            headers = cells
            continue
        if len(cells) != len(headers):
            continue
        id_column = next((headers.index(label) for label in ("FID", "问题编号", "问题ID", "序号/FID") if label in headers), None)
        rule_column = next((headers.index(label) for label in ("最终规则号", "规则号") if label in headers), None)
        if id_column is not None and rule_column is not None:
            id_match = re.search(rf"(?<![A-Za-z0-9-])({FINDING_ID_PATTERN})(?![A-Za-z0-9-])", cells[id_column])
            rule_match = re.fullmatch(r"`?\*?(R\d{2,})\*?`?", cells[rule_column])
            if id_match and len(set(re.findall(r"\bR\d{2,}\b", cells[rule_column]))) > 1:
                table_order.append(id_match.group(1))
                table_conflicts.add(id_match.group(1))
            if id_match and rule_match:
                finding_id, rule = id_match.group(1), rule_match.group(1)
                if finding_id not in table_rules:
                    table_order.append(finding_id)
                    table_rules[finding_id] = rule
                elif table_rules[finding_id] != rule:
                    table_conflicts.add(finding_id)
    warnings: list[str] = []
    explicit_mappings, explicit_conflicts = _explicit_candidate_mappings(markdown)
    warnings.extend(f"finding_id_mapping_conflict:{item}" for item in sorted(explicit_conflicts))
    heading_rules: dict[str, set[str]] = {}
    detail_order: list[str] = []
    for index, heading in enumerate(headings):
        finding_id, _, title = heading.groups()
        if finding_id not in heading_rules:
            heading_rules[finding_id] = set()
            detail_order.append(finding_id)
        end = headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
        section = markdown[heading.end():end]
        title_rule = RULE_ID_RE.search(title)
        field_rules = re.findall(
            r"(?m)^\s*-\s+\*\*规则号\*\*[：:]\s*`?(R\d{2,})`?\s*$", section
        )
        heading_rules[finding_id].update(field_rules)
        if title_rule:
            heading_rules[finding_id].add(title_rule.group(1))

    ordered_ids = list(dict.fromkeys([*table_order, *detail_order]))
    for finding_id in ordered_ids:
        if finding_id not in heading_rules:
            heading_rules[finding_id] = set()
    canonical_rules: dict[str, str] = {}
    reserved: dict[str, set[int]] = {}
    for finding_id in ordered_ids:
        canonical = re.fullmatch(r"F-(R\d{2,})-(\d{4,})", finding_id)
        if canonical:
            rule, number = canonical.groups()
            canonical_rules[finding_id] = rule
            reserved.setdefault(rule, set()).add(int(number))
    for finding_id in ordered_ids:
        rules = heading_rules[finding_id]
        rule = table_rules.get(finding_id)
        if finding_id in table_conflicts:
            warnings.append(f"finding_id_rule_conflict:{finding_id}")
            continue
        if rule is None and len(rules) == 1:
            rule = next(iter(rules))
        if finding_id in canonical_rules:
            mapping[finding_id] = finding_id
            if rule is not None and canonical_rules[finding_id] != rule:
                warnings.append(f"finding_id_rule_conflict:{finding_id}")
            continue
        if rule is None:
            warning = (f"finding_id_rule_conflict:{finding_id}" if rules else
                       f"finding_id_rule_unassigned:{finding_id}")
            warnings.append(warning)
            continue
        number = counts.get(rule, 0) + 1
        while number in reserved.get(rule, set()):
            number += 1
        counts[rule] = number
        reserved.setdefault(rule, set()).add(number)
        mapping[finding_id] = f"F-{rule}-{number:04d}"

    def endpoint_rule(finding_id: str) -> str | None:
        if finding_id in table_conflicts:
            return None
        table_rule = table_rules.get(finding_id)
        if table_rule is not None:
            return table_rule
        canonical = re.fullmatch(r"F-(R\d{2,})-\d{4,}", finding_id)
        if canonical:
            return canonical.group(1)
        rules = heading_rules.get(finding_id, set())
        return next(iter(rules)) if len(rules) == 1 else None

    def resolve(source: str, trail: set[str]) -> str | None:
        if source in explicit_conflicts or source in table_conflicts:
            return None
        target = explicit_mappings.get(source)
        if target is None:
            return source
        if target == source:
            return source
        if source in trail or target in trail:
            return None
        if target not in ordered_ids:
            return None
        return resolve(target, trail | {source})

    for source, target in explicit_mappings.items():
        if source in explicit_conflicts or source not in ordered_ids:
            continue
        endpoint = resolve(source, set())
        if endpoint is None:
            warnings.append(f"finding_id_mapping_invalid:{source}")
            continue
        source_rule = endpoint_rule(source)
        target_rule = endpoint_rule(endpoint)
        if source_rule is None or target_rule is None or source_rule != target_rule:
            warnings.append(f"finding_id_mapping_invalid:{source}")
            continue
        canonical_target = mapping.get(endpoint)
        if canonical_target is not None:
            mapping[source] = canonical_target

    if not mapping:
        return markdown, warnings
    if published_ids is not None:
        published_ids.update(mapping)
    id_pattern = re.compile(r"(?<![A-Za-z0-9-])(" + "|".join(
        re.escape(item) for item in sorted(mapping, key=len, reverse=True)
    ) + r")(?![A-Za-z0-9])")
    return id_pattern.sub(lambda match: mapping[match.group(1)], markdown), warnings


def published_merge_targets(markdown: str, verified_targets: dict[str, str]) -> dict[str, str]:
    """Map independently verified candidate pairs to their same-rule publication IDs."""
    if not verified_targets:
        return {}
    published: dict[str, str] = {}
    _, warnings = normalize_published_finding_ids(markdown, published_ids=published)
    invalid = {warning.rsplit(":", 1)[-1] for warning in warnings}
    conflicts = set()
    result = {}
    for source, target in verified_targets.items():
        left, right = published.get(source, ""), published.get(target, "")
        if (source in invalid or target in invalid or not left or not right or left == right
                or left.rsplit("-", 1)[0] != right.rsplit("-", 1)[0]):
            continue
        if left in result and result[left] != right:
            conflicts.add(left)
        result[left] = right
    return {left: right for left, right in result.items() if left not in conflicts and right not in conflicts}
