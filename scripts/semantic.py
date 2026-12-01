#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""semantic.py — 全部已有引用与缺引论断的语义证据底稿和判断合并。

确定性脚本负责定位、绑定与候选排序；Agent 负责判断文献是否真正支持句子。
已有引用按 (occurrence_id, record_id) 逐对核验，缺引论断按 claim_id 核验。
合并时校验标识符、刷新覆盖台账与人读报告，不把语义建议冒充为已改稿。
"""
from __future__ import annotations

import json
import os

from cite_lib import collapse_ws
from scan_manuscript import split_sentences
from structure import score_records_for_sentence

VERDICTS = ("support", "partial", "no_support", "insufficient_evidence")


def _record_evidence(r):
    return {
        "record_id": r.get("id"),
        "title": r.get("title"),
        "title_alt": r.get("title_alt") or "",
        "authors": [a.get("raw") or a.get("family") for a in (r.get("authors") or [])],
        "year": r.get("year"),
        "container": r.get("container"),
        "type": r.get("type"),
        "doi": r.get("doi") or "",
        "source_ids": r.get("source_ids") or [],
        "origin_file": r.get("_origin_file") or "",
        "keywords": r.get("keywords") or [],
        "abstract": collapse_ws((r.get("abstract") or "")[:700]),
    }


def _sentence_for_occurrence(text, occurrence):
    start = occurrence.get("start") or 0
    end = occurrence.get("end") or start
    for s, e, segment in split_sentences(text):
        if s <= start < e or (start == end and s <= start <= e):
            return collapse_ws(segment.strip())[:800]
    return collapse_ws(text[max(0, start - 300):min(len(text), end + 300)])[:800]


def build_claim_dossier(claim_candidates, records, gap_insertions=None, gap_skipped=None,
                        top_k=3, occurrences=None, bindings=None, manuscript_text=None):
    """构造全量语义底稿：已有引用逐点逐文献，缺引论断逐句。"""
    gap_insertions = gap_insertions or []
    gap_skipped = gap_skipped or []
    occurrences = occurrences or []
    bindings = bindings or {}
    manuscript_text = manuscript_text or ""
    rec_by_id = {r.get("id"): r for r in records}
    dossier = []

    # 已有引用也必须核验；只检查缺引论断会漏掉“挂错文献”的主要风险。
    for occurrence in occurrences:
        if occurrence.get("agent_reviewed"):
            # 该插入由 source_claim_id 对应的 Agent support 判断驱动，不重复计入审计对象。
            continue
        occ_id = occurrence.get("occ_id")
        binding = bindings.get(occ_id) or {}
        cited_ids = binding.get("record_ids") or []
        sentence = _sentence_for_occurrence(manuscript_text, occurrence)
        cited = [_record_evidence(rec_by_id[rid]) for rid in cited_ids if rid in rec_by_id]
        alternatives = []
        if not cited:
            ranked = score_records_for_sentence(sentence, records)
            for item in ranked[:top_k]:
                record = rec_by_id.get(item.get("record_id"))
                if record is None:
                    continue
                evidence = _record_evidence(record)
                evidence.update({"score": item.get("score"),
                                 "shared_terms": item.get("shared_terms"),
                                 "evidence": item.get("evidence")})
                alternatives.append(evidence)
        # 已绑定引用只呈现实际被引记录；未绑定项才给替代候选，控制上下文体积。
        candidates = cited + alternatives
        dossier.append({
            "claim_id": occ_id,
            "subject_type": "existing_citation",
            "occurrence_id": occ_id,
            "line": occurrence.get("line"),
            "section": occurrence.get("section") or "",
            "sentence": sentence,
            "citation_marker": occurrence.get("raw") or "",
            "binding_status": binding.get("status") or "unresolved",
            "cited_record_ids": cited_ids,
            "cited_records": cited,
            "review_required": ([{"record_id": rid} for rid in cited_ids]
                                if cited_ids else [{"record_id": None}]),
            "top_candidates": candidates[:max(top_k, len(cited))],
            "machine_disposition": {"disposition": "existing_citation"},
        })

    decided = {}
    for item in gap_insertions:
        decided[item.get("cand_id")] = {"disposition": "inserted",
                                       "record_id": item.get("record_id"),
                                       "score": item.get("score")}
    for item in gap_skipped:
        decided[item.get("cand_id")] = {"disposition": "skipped",
                                       "reason": item.get("reason"),
                                       "detail": item.get("detail")}

    for claim in claim_candidates:
        sentence = claim.get("sentence") or ""
        ranked = score_records_for_sentence(sentence, records)
        top = []
        for item in ranked[:top_k]:
            record = rec_by_id.get(item.get("record_id"))
            if record is None:
                continue
            evidence = _record_evidence(record)
            evidence.update({"score": item.get("score"),
                             "shared_terms": item.get("shared_terms"),
                             "evidence": item.get("evidence")})
            top.append(evidence)
        dossier.append({
            "claim_id": claim.get("cand_id"),
            "subject_type": "uncited_claim",
            "line": claim.get("line"),
            "sentence": sentence,
            "kinds": claim.get("kinds") or [],
            "review_required": [{"record_id": None}],
            "machine_disposition": decided.get(claim.get("cand_id")),
            "top_candidates": top,
        })
    return dossier


def _resolve_path(data, dotted):
    current = data
    for part in (dotted or "").split("."):
        if not part:
            return None, False
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None, False
    return current, True


def _refresh_contract_projections(result):
    for field, mapping in (result.get("contract_mapping") or {}).items():
        source = (mapping or {}).get("source")
        if not source or source == field:
            continue
        value, ok = _resolve_path(result, source)
        if ok:
            result[field] = value
            if "." in field:
                parts = field.split(".")
                current = result
                for part in parts[:-1]:
                    if not isinstance(current.get(part), dict):
                        current[part] = {}
                    current = current[part]
                current[parts[-1]] = value


def _refresh_artifacts(result, out_dir, names):
    artifacts = [a for a in (result.get("artifacts") or [])
                 if a.get("path") not in names]
    import hashlib
    for name in sorted(names):
        path = os.path.join(out_dir, name)
        if not os.path.isfile(path):
            continue
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        artifacts.append({"path": name, "bytes": os.path.getsize(path),
                          "sha256": h.hexdigest()})
    result["artifacts"] = artifacts


def _refresh_human_reports(result, out_dir):
    import answer_doc
    import run_all
    ctx = answer_doc.context_from_result(result)
    answer = answer_doc.render_answer(ctx)
    report = run_all._render_report(ctx)
    for name, text in (("answer.md", answer), ("report.md", report)):
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    _refresh_artifacts(result, out_dir, {"answer.md", "report.md", "result.json"})


def merge_claim_judgments(work_dir, out_dir, judgments):
    """校验并合并 Agent 判断，返回实际覆盖数和拒绝原因。"""
    result_path = os.path.join(out_dir, "result.json")
    if not os.path.isfile(result_path):
        return {"error": "result.json 不存在，无法合并判断"}
    with open(result_path, encoding="utf-8") as fh:
        result = json.load(fh)
    dossier_path = os.path.join(out_dir, "claim_dossier.json")
    with open(dossier_path, encoding="utf-8") as fh:
        dossier = json.load(fh)
    items = {x.get("claim_id"): x for x in dossier.get("claims") or []}
    by_claim = {c.get("cand_id"): c for c in
                (result.get("consistency") or {}).get("claim_candidates") or []}

    accepted = {}
    rejected = []
    for index, judgment in enumerate(judgments, 1):
        cid = judgment.get("claim_id")
        verdict = judgment.get("verdict")
        rid = judgment.get("record_id") or None
        item = items.get(cid)
        if item is None:
            rejected.append({"index": index, "claim_id": cid, "reason": "unknown_claim_id"})
            continue
        if verdict not in VERDICTS:
            rejected.append({"index": index, "claim_id": cid, "reason": "invalid_verdict"})
            continue
        if not (judgment.get("reasoning") or "").strip():
            rejected.append({"index": index, "claim_id": cid, "reason": "reasoning_required"})
            continue
        allowed = {x.get("record_id") for x in item.get("top_candidates") or []}
        if item.get("subject_type") == "uncited_claim" and verdict in ("no_support", "insufficient_evidence"):
            allowed.add(None)
        if item.get("subject_type") == "existing_citation":
            allowed = set(item.get("cited_record_ids") or [])
            if not allowed:
                allowed = {None}
        if rid not in allowed:
            rejected.append({"index": index, "claim_id": cid, "record_id": rid,
                             "reason": "record_not_cited_or_not_a_supplied_candidate"})
            continue
        if item.get("subject_type") == "uncited_claim" and verdict in ("support", "partial") and not rid:
            rejected.append({"index": index, "claim_id": cid, "reason": "record_id_required"})
            continue
        key = (cid, rid) if item.get("subject_type") == "existing_citation" else (cid, None)
        accepted[key] = {
            "claim_id": cid,
            "subject_type": item.get("subject_type"),
            "occurrence_id": item.get("occurrence_id"),
            "sentence": item.get("sentence") or (by_claim.get(cid) or {}).get("sentence", ""),
            "citation_marker": item.get("citation_marker") or "",
            "verdict": verdict,
            "record_id": rid,
            "reasoning": judgment.get("reasoning"),
            "confidence": judgment.get("confidence"),
        }

    merged = list(accepted.values())
    required = []
    for item in items.values():
        if item.get("subject_type") == "existing_citation":
            for review in item.get("review_required") or [{"record_id": None}]:
                required.append((item.get("claim_id"), review.get("record_id")))
        else:
            required.append((item.get("claim_id"), None))
    judged_keys = set(accepted)
    missing = [{"claim_id": cid, "record_id": rid} for cid, rid in required
               if (cid, rid) not in judged_keys]
    coverage = {
        "required": len(required),
        "judged": len(required) - len(missing),
        "missing": missing,
        "rejected": rejected,
        "complete": not missing and not rejected,
        "scope": "all existing citation-record pairs and all uncited claim candidates",
    }
    result["claim_source_matches"] = merged
    result["semantic_coverage"] = coverage
    result.setdefault("consistency", {})
    result["consistency"]["claim_source_matches"] = merged
    result["consistency"]["semantic_coverage"] = coverage

    # 幂等刷新本模块产生的状态和人工项，不重复追加。
    generated_u = {"semantic_coverage_incomplete", "semantic_judgment_rejected",
                   "claim_insufficient_evidence", "claim_citation_mismatch"}
    result["uncertainties"] = [u for u in result.get("uncertainties") or []
                               if u.get("kind") not in generated_u]
    result["manual_review"] = [m for m in result.get("manual_review") or []
                               if m.get("kind") != "semantic_citation_review"]
    if missing:
        result["uncertainties"].append({
            "kind": "semantic_coverage_incomplete",
            "detail": f"语义核验仅覆盖 {coverage['judged']}/{coverage['required']} 个必需对象",
            "items": missing[:50],
        })
    if rejected:
        result["uncertainties"].append({"kind": "semantic_judgment_rejected",
                                       "detail": f"拒绝 {len(rejected)} 条非法或无来源的判断",
                                       "items": rejected[:50]})
    n_insufficient = sum(1 for m in merged if m.get("verdict") == "insufficient_evidence")
    mismatches = [m for m in merged if m.get("subject_type") == "existing_citation"
                  and m.get("verdict") in ("no_support", "partial", "insufficient_evidence")]
    if n_insufficient:
        result["uncertainties"].append({
            "kind": "claim_insufficient_evidence",
            "detail": f"{n_insufficient} 条判断为证据不足；未硬套文献"})
    if mismatches:
        result["uncertainties"].append({
            "kind": "claim_citation_mismatch",
            "detail": f"{len(mismatches)} 个已有引用—文献对需复核；未自动删除引用"})
    for match in mismatches:
        result["manual_review"].append({
            "kind": "semantic_citation_review", "occurrence_id": match.get("occurrence_id"),
            "record_id": match.get("record_id"), "why": match.get("verdict"),
            "sentence": match.get("sentence"), "suggest": match.get("reasoning")})

    # 语义审计缺失/拒绝始终显式记录，但不把附加审计未完成误报为确定性改稿失败。
    # 机械交付状态只由解析、契约和机械核验决定；科学支撑强度由本审计单独呈现。
    coverage["audit_note"] = (
        "语义审计与机械交付状态分离；missing/rejected 不会从结果中隐藏，需人工或 Agent 复核。")
    if coverage["complete"]:
        mechanical = (result.get("verification") or {}).get("mechanical_checks") or {}
        if (mechanical.get("status") == "pass" and not (result.get("contract_unmet") or [])
                and (result.get("parse") or {}).get("overall") != "failed"):
            result["status"] = "success"
            result["case_status"] = "complete"
            result["case_status_reason"] = "契约字段、六类动作、机械核验与全量语义审计均通过校验"
            import answer_doc
            import run_all
            result["status_reason"] = run_all._compose_reason(answer_doc.context_from_result(result))

    # 二次运行时 support 已进入成品；只运行 merge 时才保留为待执行建议。
    applied_ids = {x.get("cand_id") for x in (result.get("insertion") or {}).get("inserted") or []
                   if x.get("selection") == "agent_semantic"}
    recommendations = [m for m in merged if m.get("subject_type") == "uncited_claim"
                       and m.get("verdict") in ("support", "partial")
                       and m.get("claim_id") not in applied_ids]
    applied = [m for m in merged if m.get("claim_id") in applied_ids]
    result.setdefault("insertion", {})["agent_recommendations"] = recommendations
    result["insertion"]["agent_applied"] = applied
    _refresh_contract_projections(result)
    _refresh_human_reports(result, out_dir)
    with open(result_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)

    return {"merged": len(merged), "semantic_coverage": coverage,
            "by_verdict": {v: sum(1 for m in merged if m.get("verdict") == v)
                           for v in VERDICTS}}


def read_judgments(path):
    """读 Agent 写的判断文件：JSON 数组或每行一条 JSON。"""
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        text = fh.read().strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
        if isinstance(obj, list):
            return obj
        if isinstance(obj, dict):
            if obj.get("judgments") or obj.get("matches"):
                return obj.get("judgments") or obj.get("matches")
            if "claim_id" in obj:
                return [obj]
            return []
    except json.JSONDecodeError:
        pass
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
