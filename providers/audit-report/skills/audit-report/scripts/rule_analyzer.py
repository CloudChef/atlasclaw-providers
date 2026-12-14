# -*- coding: utf-8 -*-
"""Dynamic rule capability analyzer for arbitrary user-uploaded audit rule documents.

Runs at shared-library ingestion/recompilation (or lazily at audit start on cache miss)
to analyze which rules can leverage whitelist deterministic precheck operators and which
require semantic or visual LLM review. By default every operator-backed rule remains in
`code_precheck_llm_review` mode so the LLM always reviews context and makes final verdicts;
only rules explicitly approved by an admin (`admin_approved_direct=True`) may opt into
`code_direct`.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Awaitable, Callable

from audit_operators import OPERATOR_REGISTRY


ANALYSIS_SCHEMA_VERSION = 1
MIN_OPERATOR_CONFIDENCE = 0.85
VALID_TRACKS = {"code_precheck_llm_review", "llm_semantic", "llm_visual", "code_direct"}


def _rule_text(rule: dict[str, Any]) -> str:
    return " ".join(
        str(rule.get(k) or "")
        for k in ("title", "item", "module", "category", "requirement", "fail_when", "check", "note")
    )


def _is_visual_rule(rule: dict[str, Any]) -> bool:
    check = rule.get("check")
    if isinstance(check, dict) and check.get("type") == "visual":
        return True
    reqs = rule.get("requires") or []
    if isinstance(reqs, str):
        reqs = [reqs]
    if "image" in reqs:
        return True
    text = _rule_text(rule)
    return any(tok in text for tok in ("照片", "图片", "曲线图", "图谱", "水印", "AI生成", "印章", "签名"))


def rules_fingerprint(rules: list[dict[str, Any]]) -> str:
    canonical = json.dumps(rules, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_rule_execution_plan(
    raw_plan: dict[str, Any] | list[dict[str, Any]],
    rules: list[dict[str, Any]],
    *,
    allow_direct_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate and sanitize a rule execution plan against the whitelist Operator Registry.

    Any unrecognized operator, malformed parameter, or confidence < 0.85 automatically
    falls back to pure LLM (`llm_visual` or `llm_semantic`).
    """
    approved_direct = set(allow_direct_ids or ())
    raw_items = raw_plan.get("rules", []) if isinstance(raw_plan, dict) else (raw_plan if isinstance(raw_plan, list) else [])
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw_items:
        if isinstance(item, dict) and isinstance(item.get("rule_id"), str) and item["rule_id"].strip():
            by_id[item["rule_id"].strip()] = item

    validated: list[dict[str, Any]] = []
    active_ops: list[str] = []
    for rule in rules:
        rid = str(rule.get("id") or rule.get("source_rule_id") or "").strip()
        if not rid:
            continue
        visual_default = "llm_visual" if _is_visual_rule(rule) else "llm_semantic"
        cand = by_id.get(rid) or {}
        raw_ops = cand.get("operators") if isinstance(cand.get("operators"), list) else []
        valid_ops: list[dict[str, Any]] = []
        for op_entry in raw_ops:
            if isinstance(op_entry, str):
                op_entry = {"name": op_entry, "params": {}}
            if not isinstance(op_entry, dict):
                continue
            name = str(op_entry.get("name") or "").strip()
            if name not in OPERATOR_REGISTRY:
                continue
            params = op_entry.get("params") if isinstance(op_entry.get("params"), dict) else {}
            valid_ops.append({"name": name, "params": params})

        try:
            conf = float(cand.get("confidence", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        conf = max(0.0, min(1.0, conf))

        track = str(cand.get("audit_track") or "").strip()
        if not valid_ops or conf < MIN_OPERATOR_CONFIDENCE or track not in VALID_TRACKS:
            valid_ops = []
            track = visual_default
            conf = conf if track == visual_default else 0.0
        else:
            if track == "code_direct" and rid not in approved_direct:
                track = "code_precheck_llm_review"
            elif track in {"llm_semantic", "llm_visual"}:
                track = "code_precheck_llm_review"

        admin_approved = bool(rid in approved_direct and valid_ops)
        if admin_approved and cand.get("admin_approved_direct"):
            track = "code_direct"

        for op in valid_ops:
            if op["name"] not in active_ops:
                active_ops.append(op["name"])

        validated.append({
            "rule_id": rid,
            "title": str(rule.get("title") or rule.get("item") or rid),
            "audit_track": track,
            "operators": valid_ops,
            "llm_focus": str(cand.get("llm_focus") or "").strip(),
            "confidence": round(conf, 3),
            "admin_approved_direct": admin_approved,
            "analysis_version": ANALYSIS_SCHEMA_VERSION,
        })

    return {
        "schema_version": ANALYSIS_SCHEMA_VERSION,
        "rules_sha256": rules_fingerprint(rules),
        "active_operators": active_ops,
        "summary": {
            "total_rules": len(validated),
            "code_precheck_llm_review": sum(1 for r in validated if r["audit_track"] == "code_precheck_llm_review"),
            "code_direct": sum(1 for r in validated if r["audit_track"] == "code_direct"),
            "llm_semantic": sum(1 for r in validated if r["audit_track"] == "llm_semantic"),
            "llm_visual": sum(1 for r in validated if r["audit_track"] == "llm_visual"),
        },
        "rules": validated,
    }


def analyze_rules_heuristic_baseline(rules: list[dict[str, Any]]) -> dict[str, Any]:
    """Fast (<10ms) deterministic structural capability mapping for arbitrary rule docs.

    Used as offline baseline when no compile-time LLM bridge is available, always
    keeping `audit_track="code_precheck_llm_review"` (never `code_direct`) so the
    audit LLM retains full final verdict authority.
    """
    proposals: list[dict[str, Any]] = []
    for rule in rules:
        rid = str(rule.get("id") or rule.get("source_rule_id") or "").strip()
        if not rid:
            continue
        text = _rule_text(rule)
        ops: list[dict[str, Any]] = []
        focus = ""
        if _is_visual_rule(rule):
            proposals.append({"rule_id": rid, "audit_track": "llm_visual", "operators": [], "confidence": 0.95})
            continue
        if any(k in text for k in ("页码连续", "页码完整", "总页数")):
            ops.append({"name": "page_continuity_check", "params": {}})
            focus = "核对代码抽取的物理页数与页脚页码序列，确认是否存在跳页或缺失"
        if any(k in text for k in ("目录", "章节号", "章节序号", "跳号")):
            ops.append({"name": "toc_and_section_check", "params": {}})
            focus = "核对代码抽取的目录页码锚点与正文各页实际章节标题序号，防止误判"
        if "报告编号" in text and any(k in text for k in ("唯一", "一致")) and "样品编号" not in text:
            ops.append({"name": "report_id_consistency", "params": {}})
            focus = "复核全文各页报告编号唯一性"
        if "样品编号" in text and "报告编号" in text:
            ops.append({"name": "id_relation_compare", "params": {"prefix_digits": 7}})
            focus = "核对代码逐位比对的报告编号数字段与具体样品编号前7位差异（样品组编号不与报告编号做映射）"
        if any(k in text for k in ("日期", "时间逻辑", "生产日期", "来样日期", "签发日期", "笔误", "时间的有效性", "时长")) and "时间戳" not in text and "曲线" not in text and "校准" not in text:
            ops.append({"name": "date_chain_check", "params": {}})
            focus = "先确认检测项目正文是否载明日期：无项目日期则无需检查并记不适用（未执行审核）；只要项目载明了日期，须核对笔误、日期链逆序、封面与分项越界冲突、日期/时长有效性及>1天重合冲突，确认即直接判不通过"
        if any(k in text for k in ("标准库", "最新版", "检测标准与标准库")):
            ops.append({"name": "excel_standard_lookup", "params": {"check_edition": True, "check_char_diff": True}})
            focus = "核对代码检出的标准号版本号与逐字符差异（含空格/符号/条款后缀）"
        if any(k in text for k in ("检测标准的一致性", "不同位置写法不一致", "缺少年代号")):
            ops.append({"name": "standard_consistency_check", "params": {}})
            focus = "核对代码检出的同一检测标准及同一报告内写法差异（年代号/符号/空格/温标/日期格式），书写有差异一律报明确问题并注明需人工核实"
        if any(k in text for k in ("设备台账", "与提供的设备台账", "设备信息与设备台账")):
            ops.append({"name": "excel_ledger_lookup", "params": {"check_status": True, "check_validity": True}})
            focus = "核对代码检出的设备台账4字段差异、停用状态及校准有效期覆盖范围（无台账或编号未命中则跳过；台账/空值填 N/A 或 / 均可但禁止空格；美工刀/划格刀算设备）"
        if any(k in text for k in ("覆盖到检测日期", "设备校准有效期核查", "重合的检测日期时段内使用了相同编号的设备", "设备信息的重复性")):
            ops.append({"name": "equipment_date_conflict_check", "params": {}})
            focus = "核对代码检出的设备校准有效期是否覆盖检测日期区间及重合日期（含同一天，≥1天）内同编号设备/试验箱复用冲突，确认即直接报明确问题并注明需人工核实"
        if any(k in text for k in ("小数点后一位", "湿度结果取整", "温湿度内容", "小数位数不一致", "数值修约")):
            ops.append({"name": "env_format_and_numeric_check", "params": {}})
            focus = "核对代码抽取的环境温湿度小数位数、同表实测数字小数位数统一性（按大多数项数位为基准）及 N/A 非法空格"

        if ops:
            proposals.append({
                "rule_id": rid,
                "audit_track": "code_precheck_llm_review",
                "operators": ops,
                "llm_focus": focus,
                "confidence": 0.90,
            })
        else:
            proposals.append({
                "rule_id": rid,
                "audit_track": "llm_semantic",
                "operators": [],
                "llm_focus": "需结合报告全文与语境进行深度语义审核",
                "confidence": 0.95,
            })
    return validate_rule_execution_plan({"rules": proposals}, rules)


async def analyze_rules_with_llm(
    rules: list[dict[str, Any]],
    submit_text: Callable[[str], Awaitable[str]] | None,
    *,
    allow_direct_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Dynamically classify arbitrary user rules at ingestion time using compile-time LLM.

    Falls back cleanly to `analyze_rules_heuristic_baseline` if no LLM bridge is provided
    or if the compile-time response is not valid JSON.
    """
    if not rules:
        return validate_rule_execution_plan({"rules": []}, [])
    if submit_text is None:
        return analyze_rules_heuristic_baseline(rules)
    compact_rules = [
        {
            "rule_id": str(r.get("id") or r.get("source_rule_id") or ""),
            "title": str(r.get("title") or r.get("item") or ""),
            "requirement": str(r.get("requirement") or r.get("fail_when") or "")[:240],
        }
        for r in rules
    ]
    op_catalog = {k: v["description"] for k, v in OPERATOR_REGISTRY.items()}
    prompt = (
        "你是审核规范能力分析器。请分析以下动态上传的审核规则，标注每条规则是否可借助白名单确定性预检算子"
        "辅助取证（`code_precheck_llm_review`），还是必须纯语义（`llm_semantic`）或视觉（`llm_visual`）审核。\n"
        "注意：绝不猜测无法严格匹配的算子；拿不准的一律归为 `llm_semantic` 或 `llm_visual`。\n\n"
        f"白名单算子目录：\n{json.dumps(op_catalog, ensure_ascii=False, indent=2)}\n\n"
        f"待分析规则列表：\n{json.dumps(compact_rules, ensure_ascii=False, separators=(',', ':'))}\n\n"
        '请只返回一个 JSON 对象：{"rules":[{"rule_id":"...","audit_track":"code_precheck_llm_review|llm_semantic|llm_visual",'
        '"operators":[{"name":"算子名","params":{}}],"llm_focus":"LLM复核重点","confidence":0.95}]}'
    )
    try:
        raw = await submit_text(prompt)
        text = str(raw or "").strip()
        fence = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        parsed = json.loads(text)
        return validate_rule_execution_plan(parsed, rules, allow_direct_ids=allow_direct_ids)
    except Exception:
        return analyze_rules_heuristic_baseline(rules)
