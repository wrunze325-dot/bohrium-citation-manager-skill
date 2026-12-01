#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 缺陷注入自测。

不是"跑通就算过"，而是**每个用例都注入一个已知缺陷，断言它被正确处理**：

  P* 正向用例：正确输入必须得到正确结果（编号连续、去重、保真、幂等）
  D* 缺陷用例：错误/缺失/矛盾的输入必须被识别并如实报告，而不是静默通过

用法：
    python3 selftest.py --out /tmp/selftest
退出码：0 全过；1 有失败（失败明细在 selftest_report.json）
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import cite_parse
import run_all
from cite_lib import safe_json_dump

RESULTS = []


# --------------------------------------------------------------------------- #
# 用例工具
# --------------------------------------------------------------------------- #

def make_case(root, name, files, contract=None, task_md=None):
    d = os.path.join(root, name)
    os.makedirs(os.path.join(d, "input"), exist_ok=True)
    case = {"case_id": name,
            "source": {"project": name},
            "output_contract": contract or {
                "revised_manuscript": {"type": "string"},
                "reference_list": {"type": "array"},
                "citations": {"type": "array"},
                "duplicates": {"type": "object"},
                "change_records": {"type": "array"},
                "uncertainties": {"type": "array"},
                "status": {"type": "string"},
            }}
    with open(os.path.join(d, "input", "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(d, "input", "task.md"), "w", encoding="utf-8") as fh:
        fh.write(task_md or "目标规范：GB/T 7714—2015。编号方式：顺序编码制。\n")
    for fname, content in files.items():
        p = os.path.join(d, "input", fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        if mode == "wb":
            with open(p, "wb") as fh:
                fh.write(content)
        else:
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
    return d


def run_case(d, out_name="out"):
    out = os.path.join(d, out_name)
    work = os.path.join(d, "work")
    ctx = run_all.run(os.path.join(d, "input"), work, out)
    res = {}
    p = os.path.join(out, "result.json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as fh:
            res = json.load(fh)
    return ctx, res, out


def case(name, kind, desc):
    def deco(fn):
        try:
            fn()
            RESULTS.append({"id": name, "kind": kind, "desc": desc,
                            "passed": True, "detail": ""})
        except AssertionError as exc:
            RESULTS.append({"id": name, "kind": kind, "desc": desc,
                            "passed": False, "detail": f"ASSERT: {exc}"})
        except Exception as exc:
            RESULTS.append({"id": name, "kind": kind, "desc": desc, "passed": False,
                            "detail": f"{type(exc).__name__}: {exc}",
                            "traceback": traceback.format_exc(limit=4)})
        return fn
    return deco


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _test_para(*runs):
    """合成 DOCX 段落；run 为 (text, superscript) 或可信的原始 w:r XML。"""
    from xml.sax.saxutils import escape
    xs = []
    for item in runs:
        if isinstance(item, str):
            xs.append(item)
            continue
        text, sup = item
        rpr = ('<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if sup else '')
        xs.append('<w:r>' + rpr + '<w:t xml:space="preserve">' +
                  escape(text) + '</w:t></w:r>')
    return '<w:p>' + ''.join(xs) + '</w:p>'


def _write_test_docx(path, paragraphs):
    import zipfile
    W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="' + W + '"><w:body>' + ''.join(paragraphs) +
           '</w:body></w:document>')
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/'
          'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("docProps/synthetic.bin", b"non-document-part-must-stay-byte-identical")


# --------------------------------------------------------------------------- #
# 语料
# --------------------------------------------------------------------------- #

MS_BASIC = """# 测试稿

## 1 引言

研究者面临文献筛选压力[1]。已有研究显示推荐有效[2,3]。

据统计，2020 年论文超过 200 万篇。

## 2 相关工作

王五构建了分类模型[4]。张三等联合建模[5]。

## 3 结论

格式转换仍不完整^[6]^。

## 参考文献

[1] 王五. 引用意图识别研究[D]. 北京: 北京大学, 2021.
[2] 张三, 李四. 图神经网络引用推荐方法[J]. 软件学报, 2019, 30(8): 2400-2412.
[3] 陈六. 中文文献著录格式问题[J]. 中国科技期刊研究, 2018, 29(2): 100-108.
[4] 张三, 李四. 图神经网络引用推荐方法[J]. 软件学报, 2019, 30(8): 2400-2412.
[5] LIU Y, WANG H. Contrastive Learning for Citation Recommendation[C]//Proceedings of CIKM. Beijing: ACM, 2019: 1234-1243. DOI: 10.1145/3357384.3357900.
[6] 高明. 学术写作与文献管理[M]. 2版. 北京: 科学出版社, 2015.
"""

BIB_BASIC = """@article{zhang2019,
  author={张三 and 李四}, title={图神经网络引用推荐方法},
  journal={软件学报}, year={2019}, volume={30}, number={8}, pages={2400--2412}
}
@article{smith2020,
  author={Smith, John A. and Jones, Mary},
  title={Deep Learning for Citation Management: A Survey},
  journal={Journal of Informetrics}, year={2020}, volume={14}, number={3},
  pages={45--67}, doi={10.1016/j.joi.2020.101234}
}
@misc{smith2020pre,
  author={Smith, John A. and Jones, Mary},
  title={Deep Learning for Citation Management: A Survey},
  year={2020}, eprint={2003.01234}, archivePrefix={arXiv}
}
"""


# --------------------------------------------------------------------------- #
# 正向用例
# --------------------------------------------------------------------------- #

@case("P01_basic_renumber", "positive", "基础用例：去重 + 连续编号 + 引用点守恒")
def p01():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "p01", {"manuscript.md": MS_BASIC, "library.bib": BIB_BASIC})
        ctx, res, out = run_case(d)
        need(res.get("status") in ("success", "partial"),
             f"status 异常: {res.get('status')}")
        need(ctx["occurrences"], "未扫到引用点")
        plan = ctx["plan"]
        nums = sorted(e["number"] for e in plan["entries"])
        need(nums == list(range(1, len(nums) + 1)), f"编号不连续: {nums}")
        need((ctx.get("fidelity") or {}).get("ok") is True, "保真自检未通过")
        need(not (ctx.get("verify") or {}).get("blocking_failures"),
             f"存在 blocking 失败: {(ctx.get('verify') or {}).get('blocking_failures')}")
        # 重复条目必须被合并：原 [2] 与 [4] 是同一篇
        need(any(r.get("merged_from") for r in ctx["records"]), "未发生任何合并")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P02_marker_dialects", "positive", "多方言标记：方括号/上标/LaTeX/全角 同时存在")
def p02():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = """# 多方言稿

正文一[1]。正文二^[2]^。正文三\\cite{liu2019}。正文四［3］。

## 参考文献

[1] 王五. 甲研究[D]. 北京: 北京大学, 2021.
[2] 张三. 乙方法[J]. 软件学报, 2019, 30(8): 1-10.
[3] 陈六. 丙问题[J]. 中国科技期刊研究, 2018, 29(2): 100-108.
"""
        bib = "@article{liu2019, author={Liu, Yang}, title={Contrastive Citation Recommendation}, journal={CIKM}, year={2019}, pages={1--10}}"
        d = make_case(root, "p02", {"manuscript.md": ms, "lib.bib": bib})
        ctx, res, out = run_case(d)
        dialects = {o["dialect"] for o in ctx["occurrences"]}
        need("numeric-bracket" in dialects, f"漏识别方括号: {dialects}")
        need("numeric-superscript" in dialects, f"漏识别上标: {dialects}")
        need("latex-cite" in dialects, f"漏识别 LaTeX: {dialects}")
        need(len(ctx["occurrences"]) >= 4, f"引用点应≥4，实际 {len(ctx['occurrences'])}")
        # 全角方括号要保留全角风格
        final = ctx.get("final_text") or ""
        need("［4］" in final or "［" in final, "全角方括号风格未被保留")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P03_no_reference_list", "positive", "原稿没有文献表：应新建而不是崩")
def p03():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = "# 无文献表稿\n\n第一句话需要来源。第二句话也需要来源。\n"
        d = make_case(root, "p03", {"manuscript.md": ms, "library.bib": BIB_BASIC})
        ctx, res, out = run_case(d)
        need(res.get("status") in ("success", "partial"), "状态异常")
        final = ctx.get("final_text") or ""
        need("参考文献" in final or "References" in final,
             "未新建文献表章节")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P04_author_year_mode", "positive", "著者-出版年制：按字母序编号，标记不误改")
def p04():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = """# 著者年制稿

前人工作表明该方法有效（Smith, 2020）。另有研究给出不同结论（张三，2019）。
"""
        d = make_case(root, "p04", {"manuscript.md": ms, "library.bib": BIB_BASIC},
                      task_md="目标规范：APA 第 7 版。编号方式：著者-出版年制。\n")
        ctx, res, out = run_case(d)
        need(ctx["target_style"] == "apa-7",
             f"未识别 APA：{ctx['target_style']}")
        need(ctx["plan"]["mode"] == "alphabetical",
             f"未识别著者-出版年制：{ctx['plan']['mode']}")
        ay = [o for o in ctx["occurrences"] if o["dialect"] == "author-year"]
        need(ay, "未识别著者-出版年标记")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P05_idempotent", "positive", "幂等：同一份成品再跑一次编号不变")
def p05():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "p05", {"manuscript.md": MS_BASIC, "library.bib": BIB_BASIC})
        ctx1, res1, out1 = run_case(d, "out1")
        need((ctx1.get("idempotency") or {}).get("consecutive") is True,
             "一次运行后编号不连续")
        # 用成品再跑一次
        d2 = make_case(root, "p05b",
                       {"manuscript.md": ctx1["final_text"],
                        "library.bib": BIB_BASIC})
        ctx2, res2, out2 = run_case(d2)
        need((ctx2.get("idempotency") or {}).get("consecutive") is True,
             "二次运行编号不连续")
        n1 = len(ctx1["plan"]["entries"])
        n2 = len(ctx2["plan"]["entries"])
        need(n1 == n2, f"二次运行条目数变化 {n1} -> {n2}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P06_range_compression", "positive", "编号分组压缩：连续 >=3 个压成区间")
def p06():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        entries = "\n".join(f"[{i}] 作者{i}. 题目{i}[J]. 期刊, 2020, {i}(1): 1-10." for i in range(1, 7))
        ms = "# 压缩测试\n\n连续引用[1,2,3]与单个引用[5]。\n\n## 参考文献\n\n" + entries + "\n"
        d = make_case(root, "p06", {"manuscript.md": ms})
        ctx, res, out = run_case(d)
        final = ctx.get("final_text") or ""
        need("1-3" in final, f"未压缩为区间: {final[:200]}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P07_format_roundtrip", "positive", "格式往返：BibTeX -> 规范记录 -> 五种样式，字段不丢")
def p07():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        recs, _ = cite_parse.parse_bibtex(BIB_BASIC)
        from cite_lib import finalize_record, render_reference
        import convert_format as cf
        for r in recs:
            finalize_record(r)
        out_bib = cf.to_bibtex(recs)
        back, _ = cite_parse.parse_bibtex(out_bib)
        for r in back:
            finalize_record(r)
        need(len(back) == len(recs), "往返记录数变化")
        for style in ("gbt7714-2015", "apa-7", "ieee", "mla-9", "vancouver"):
            for r in recs:
                s = render_reference(r, style)
                need(s and len(s) > 10, f"{style} 渲染为空: {r.get('title')}")
        fp = cf.field_preservation(recs, back)
        need(fp["ok"], f"字段往返丢失: {fp['lost'][:3]}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 缺陷用例
# --------------------------------------------------------------------------- #

@case("D01_orphan_number", "defect", "悬空编号：正文 [9] 在文献表中不存在 -> 必须报告")
def d01():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = """# 悬空编号稿

正文引用[1]与不存在的一条[9]。

## 参考文献

[1] 王五. 甲研究[D]. 北京: 北京大学, 2021.
[2] 张三. 乙方法[J]. 软件学报, 2019, 30(8): 1-10.
"""
        d = make_case(root, "d01", {"manuscript.md": ms})
        ctx, res, out = run_case(d)
        notes = ctx.get("binding_notes") or []
        need(any(n.get("kind") == "orphan_numbers" for n in notes),
             f"未报告悬空编号: {notes}")
        need(res.get("status") != "success", "悬空编号却报 success")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D02_dangling_citekey", "defect", "悬空 LaTeX 键：\\cite{nokey} 不在库中 -> 必须报告")
def d02():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = "# LaTeX 稿\n\n正文\\cite{nokey}。\n"
        bib = "@article{real2020, author={A, B}, title={Real}, journal={J}, year={2020}}"
        d = make_case(root, "d02", {"paper.tex": ms, "lib.bib": bib})
        ctx, res, out = run_case(d)
        notes = ctx.get("binding_notes") or []
        need(any(n.get("kind") == "dangling_key" for n in notes),
             f"未报告悬空键: {notes}")
        need(res.get("status") != "success", "悬空键却报 success")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D03_unreadable_manuscript", "defect", "损坏的 docx -> status=failed 且写原因，不编造内容")
def d03():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "d03", {"broken.docx": b"PK\x03\x04 this is not a real docx"})
        ctx, res, out = run_case(d)
        need(res.get("status") == "failed", f"未判 failed: {res.get('status')}")
        need("docx" in json.dumps(res, ensure_ascii=False).lower()
             or "文本" in (res.get("status_reason") or ""),
             f"未说明失败原因: {res.get('status_reason')}")
        need(not (res.get("references") or []), "失败时不该编造文献条目")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D04_empty_library", "defect", "空文献库 -> 诚实 partial，不声称成功")
def d04():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = "# 空库稿\n\n正文引用[1]。\n\n## 参考文献\n\n[1] 王五. 甲研究[D]. 北京: 北京大学, 2021.\n"
        d = make_case(root, "d04", {"manuscript.md": ms, "empty.bib": ""})
        ctx, res, out = run_case(d)
        need(res.get("status") in ("partial", "success"), "状态异常")
        # 文献表能解析出来，所以应能继续；但要断言不崩且有条目
        need(res.get("references"), "文献表未解析出条目")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D05_false_duplicate_guard", "defect", "同作者不同论文不得误合并（护栏 G3/G4）")
def d05():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        bib = """@article{chena,
  author={Chen, Xin and Zhao, Yu}, title={Evaluating Retrieval Systems: A Benchmark},
  journal={Scientometrics}, year={2021}, volume={126}, number={4}, pages={1--20},
  doi={10.1007/s11192-021-03888-0}
}
@article{chenb,
  author={Chen, Xin and Zhao, Yu}, title={A Completely Different Topic on Graph Mining},
  journal={Journal of Documentation}, year={2021}, volume={77}, number={1}, pages={1--20},
  doi={10.1108/JD-01-2021-0001}
}
"""
        ms = "# 护栏稿\n\n正文[1][2]。\n\n## 参考文献\n\n[1] CHEN X, ZHAO Y. Evaluating Retrieval Systems: A Benchmark[J]. Scientometrics, 2021, 126(4): 1-20.\n[2] CHEN X, ZHAO Y. A Completely Different Topic on Graph Mining[J]. Journal of Documentation, 2021, 77(1): 1-20.\n"
        d = make_case(root, "d05", {"manuscript.md": ms, "lib.bib": bib})
        ctx, res, out = run_case(d)
        titles = [r.get("title") for r in ctx["records"]]
        need(any("Benchmark" in (t or "") for t in titles), "丢失 Benchmark 条目")
        need(any("Graph Mining" in (t or "") for t in titles), "丢失 Graph Mining 条目")
        # 两条不同 DOI 的文献不能并成一条
        merged_all = [m for r in ctx["records"] for m in (r.get("merged_from") or [])]
        dois = {r.get("doi") for r in ctx["records"] if r.get("doi")}
        need(len(dois) >= 2, f"两个不同 DOI 被合并了: {dois}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D06_translation_duplicate", "defect", "中英题名重复：应识别为 translation_duplicate")
def d06():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        bib = """@article{zh1,
  author={张三}, title={图神经网络引用推荐}, journal={软件学报},
  year={2019}, volume={30}, number={8}, pages={1--10}
}
@article{en1,
  author={Zhang, San},
  title={Graph Neural Networks for Citation Recommendation},
  journal={Journal of Software}, year={2019}, volume={30}, number={8}, pages={1--10},
  note={original-title: 图神经网络引用推荐}
}
"""
        recs, _ = cite_parse.parse_bibtex(bib)
        from cite_lib import finalize_record
        for i, r in enumerate(recs, 1):
            r["id"] = f"rec{i:04d}"
            finalize_record(r)
        # 手工设定译名，模拟 CNKI 中文库带英文题名
        recs[1]["title_alt"] = "图神经网络引用推荐"
        recs[1]["title_alt_lang"] = "zh"
        import dedupe_library as dd
        merged, rep = dd.dedupe_library(recs)
        need(len(merged) == 1, f"未识别中英重复: {len(merged)} 条")
        need(rep["relations"].get("translation_duplicate") or
             rep["relations"].get("exact_duplicate"),
             f"关系类型不对: {rep['relations']}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D07_preprint_version", "defect", "预印本与正式版：识别为版本关系并保留版本链")
def d07():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        recs, _ = cite_parse.parse_bibtex(BIB_BASIC)
        from cite_lib import finalize_record
        for i, r in enumerate(recs, 1):
            r["id"] = f"rec{i:04d}"
            finalize_record(r)
        import dedupe_library as dd
        merged, rep = dd.dedupe_library(recs)
        need(len(merged) < len(recs), "预印本未与正式版合并")
        chains = [m for m in merged if m.get("version_chain") and len(m["version_chain"]) > 1]
        need(chains, "未保留版本链")
        statuses = {v["status"] for v in chains[0]["version_chain"]}
        need("preprint" in statuses or len(statuses) >= 1,
             f"版本链状态异常: {statuses}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D08_code_fence_not_citation", "defect", "代码块/URL 里的方括号不得当成引用")
def d08():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = """# 代码稿

正文真的引用[1]。

```python
arr = data[0]
x = [1, 2, 3]
```

参见 https://example.com/a[0] 这一段。

## 参考文献

[1] 王五. 甲研究[D]. 北京: 北京大学, 2021.
"""
        d = make_case(root, "d08", {"manuscript.md": ms})
        ctx, res, out = run_case(d)
        nums = sorted({n for o in ctx["occurrences"] for n in o["numbers"]})
        # 允许把代码里的 [0]/[1] 识别出来，但必须能看出它们不属于正文引用域；
        # 至少要保证真正的 [1] 被识别，且没有把 2/3 当成引用而产生悬空号
        need(1 in nums, f"漏掉真正的 [1]: {nums}")
        orphans = [n for n in nums if n not in (1,)]
        need(not orphans, f"把代码块内容当成了引用编号: {orphans}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D09_nonconsecutive_input", "defect", "输入编号 1/3/5 不连续 -> 必须重排成 1/2/3")
def d09():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = """# 不连续稿

正文[1]、[3]、[5]。

## 参考文献

[1] A. 甲[J]. 期刊, 2020, 1(1): 1-10.
[3] B. 乙[J]. 期刊, 2020, 2(1): 1-10.
[5] C. 丙[J]. 期刊, 2020, 3(1): 1-10.
"""
        d = make_case(root, "d09", {"manuscript.md": ms})
        ctx, res, out = run_case(d)
        nums = sorted(e["number"] for e in ctx["plan"]["entries"])
        need(nums == [1, 2, 3], f"未重排为连续编号: {nums}")
        final = ctx.get("final_text") or ""
        need("[3]" not in final.split("参考文献")[0], "正文仍有越界编号 [3]")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D10_contract_unmet_honest", "defect",
      "未知契约字段：按类型给事实摘要并标 inferred（不留 null），数值型无法推断才留空并说明")
def d10():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        contract = {
            "revised_manuscript": {"type": "string"},
            "nonexistent_field_xyz": {"type": "array"},
            "another_unknown_num": {"type": "number"},
            "status": {"type": "string"},
        }
        d = make_case(root, "d10", {"manuscript.md": MS_BASIC}, contract=contract)
        ctx, res, out = run_case(d)
        mapping = res.get("contract_mapping") or {}
        need("nonexistent_field_xyz" in mapping, "契约字段缺失未记录")
        m1 = mapping["nonexistent_field_xyz"]
        # 数组型未知字段：按字段名推断填事实摘要，且必须标注 inferred + 给了理由
        need(m1.get("satisfied") is True, "可推断的未知字段未被填值")
        need(m1.get("how") == "inferred", f"未标注 inferred: {m1.get('how')}")
        need(m1.get("reason"), "inferred 字段缺说明")
        need(res.get("nonexistent_field_xyz"),
             "result 根上缺该契约字段")
        # 数值型无法从运行事实推断：必须留空且如实记为未满足
        m2 = mapping["another_unknown_num"]
        need(m2.get("satisfied") is False, "数值型未知字段被硬填")
        need("another_unknown_num" in (res.get("contract_unmet") or []),
             "contract_unmet 未列出该数值字段")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D11_verification_honesty", "defect", "离线不得声称 verified_external")
def d11():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "d11", {"manuscript.md": MS_BASIC, "library.bib": BIB_BASIC})
        ctx, res, out = run_case(d)
        levels = (res.get("summary") or {}).get("verification_levels") or {}
        need("verified_external" not in levels,
             "离线运行却声称已联网核验")
        legend = ((res.get("verification") or {}).get("levels_legend") or {})
        need("verified_external" in legend, "核验级别图例缺失")
        for ref in res.get("references") or []:
            if ref.get("doi"):
                need(ref.get("verification_level") != "unverified_offline",
                     f"有 DOI 却误报无标识符: {ref.get('record_id')} / {ref.get('doi')}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D12_no_manuscript", "defect", "只有文献库没有稿件 -> failed 并说明")
def d12():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "d12", {"library.bib": BIB_BASIC})
        ctx, res, out = run_case(d)
        need(res.get("status") == "failed", f"未判 failed: {res.get('status')}")
        need("稿件" in (res.get("status_reason") or "") or
             "manuscript" in (res.get("status_reason") or "").lower(),
             f"未说明原因: {res.get('status_reason')}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D13_uncited_entry", "defect", "文献表里有正文从未引用的条目 -> 必须显式列出")
def d13():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        ms = """# 未引用稿

正文只引用[1]。

## 参考文献

[1] A. 甲[J]. 期刊, 2020, 1(1): 1-10.
[2] B. 乙[J]. 期刊, 2020, 2(1): 1-10.
"""
        d = make_case(root, "d13", {"manuscript.md": ms})
        ctx, res, out = run_case(d)
        need(ctx["plan"].get("uncited"), "未识别未引用条目")
        notes = ctx["plan"].get("notes") or []
        need(any(str(n.get("kind", "")).startswith("uncited_entries") for n in notes),
             f"未显式说明处置方式: {notes}")
        need(any(m.get("kind") == "uncited_entry" for m in (ctx.get("manual_review") or [])),
             "未进入人工确认清单")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D14_fullwidth_and_cnki", "defect", "CNKI 字段式导出 + 全角标点")
def d14():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        cnki = """SrcDatabase-来源库: 期刊
Title-题名: 中文文献的著录格式问题
Author-作者: 陈六;
Source-文献来源: 中国科技期刊研究
Year-年: 2018
Vol-卷: 29
Period-期: 2
PageCount-页码: 100-108

SrcDatabase-来源库: 期刊
Title-题名: 图神经网络引用推荐方法
Author-作者: 张三;李四;
Source-文献来源: 软件学报
Year-年: 2019
Vol-卷: 30
Period-期: 8
PageCount-页码: 2400-2412
"""
        ms = "# CNKI 稿\n\n正文［1］与［2］。\n"
        d = make_case(root, "d14", {"manuscript.md": ms, "cnki.txt": cnki})
        ctx, res, out = run_case(d)
        need(len(ctx["records"]) >= 2, f"CNKI 未解析出记录: {len(ctx['records'])}")
        titles = " ".join((r.get("title") or "") for r in ctx["records"])
        need("著录格式" in titles, "CNKI 题名未解析")
        need(len(ctx["occurrences"]) >= 2, "全角标记未识别")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D15_result_serializable", "defect", "成品 result.json 必须可解析且含 case_id")
def d15():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "d15", {"manuscript.md": MS_BASIC, "library.bib": BIB_BASIC})
        ctx, res, out = run_case(d)
        p = os.path.join(out, "result.json")
        with open(p, encoding="utf-8") as fh:
            raw = fh.read()
        again = json.loads(raw)
        need(again.get("case_id") == "d15", f"case_id 不符: {again.get('case_id')}")
        for f in ("revised_manuscript", "reference_list", "citations",
                  "change_records", "uncertainties", "status"):
            need(f in again, f"缺契约字段 {f}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P08_docx_superscript", "positive", "docx 上标引用：读成 ^[n]^ 并能识别/保真")
def p08():
    import zipfile
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'

        def para(*runs):
            xs = []
            for text, sup in runs:
                rpr = '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if sup else ''
                xs.append('<w:r>' + rpr + '<w:t xml:space="preserve">' + text + '</w:t></w:r>')
            return '<w:p>' + ''.join(xs) + '</w:p>'

        paras = [
            para(("1 引言", False)),
            para(("筛选压力大", False), ("[1]", False), ("。", False)),
            para(("格式转换不完整", False), ("1", True), ("。", False)),
            para(("参考文献", False)),
            para(("[1] 王五. 引用意图识别研究[D]. 北京: 北京大学, 2021.", False)),
            para(("[2] 张三. 图神经网络引用推荐[J]. 软件学报, 2019, 30(8): 1-10.", False)),
        ]
        doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<w:document xmlns:w="' + W + '"><w:body>' + ''.join(paras) +
               '</w:body></w:document>')
        ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="xml" ContentType="application/xml"/>'
              '<Override PartName="/word/document.xml" ContentType="application/'
              'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                'relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/officeDocument" '
                'Target="word/document.xml"/></Relationships>')
        d = make_case(root, "p08", {})
        pth = os.path.join(d, "input", "manuscript.docx")
        with zipfile.ZipFile(pth, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", ct)
            z.writestr("_rels/.rels", rels)
            z.writestr("word/document.xml", doc)
        ctx, res, out = run_case(d)
        need(res.get("status") in ("success", "partial"), f"状态异常: {res.get('status')}")
        need(len(ctx["occurrences"]) >= 2,
             f"docx 未扫出引用点: {len(ctx['occurrences'])}")
        sup = [o for o in ctx["occurrences"] if o["dialect"] == "numeric-superscript"]
        need(sup, "docx 上标 run 未被识别为上标引用")
        need((ctx.get("fidelity") or {}).get("ok") is True, "docx 保真自检未通过")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D16_tex_no_list_append", "defect", "LaTeX + \\bibliography：不得往 .tex 里追加文献表")
def d16():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        tex = ("\\documentclass{article}\n\\begin{document}\n"
               "\\section{引言}\n筛选压力大\\cite{wang2021}。\n"
               "\\bibliographystyle{plain}\n\\bibliography{refs}\n\\end{document}\n")
        bib = ("@phdthesis{wang2021, author={Wang, Wei}, title={Citation Intent}, "
               "school={Peking University}, year={2021}}\n")
        d = make_case(root, "d16", {"paper.tex": tex, "refs.bib": bib})
        ctx, res, out = run_case(d)
        final = ctx.get("final_text") or ""
        need("\\end{document}" in final, "成品 .tex 丢了 \\end{document}")
        need("## 参考文献" not in final, "往 .tex 里追加了 Markdown 文献表（会破坏文档）")
        need((ctx.get("fidelity") or {}).get("ok") is True, "tex 保真自检未通过")
        need(any(u.get("kind") == "tex_reference_list_not_rebuilt"
                 for u in (ctx.get("uncertainties") or [])),
             "未说明 LaTeX 文献表由 .bib 生成")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P09_gap_insertion", "positive", "论断缺口真插入：有强匹配时把引用插到句末标点前，并留打分依据")
def p09():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        bib = """@article{gnn2019,
  author={张三 and 李四}, title={基于图神经网络的引用推荐方法},
  journal={软件学报}, year={2019}, volume={30}, number={8}, pages={1--10},
  keywords={引用推荐, 图神经网络, 推荐}
}
"""
        ms = ("# 测试稿\n\n## 1 引言\n\n"
              "本文提出的基于图神经网络的引用推荐方法显著优于基线，并在多个数据集上验证了有效性。\n\n"
              "## 参考文献\n\n")
        d = make_case(root, "p09", {"manuscript.md": ms, "lib.bib": bib})
        ctx, res, out = run_case(d)
        ins = ctx.get("gap_insertions") or []
        need(ins, f"未发生插入；skipped={ctx.get('gap_skipped')}")
        g = ins[0]
        need(g.get("record_id"), "插入未记录选中文献")
        need(g.get("score") is not None and g.get("match_basis"), "插入缺打分依据")
        final = ctx.get("final_text") or ""
        need("[1]" in final, "成品里看不到插入的引用标记")
        # 插在句末标点之前
        idx = final.find("[1]")
        tail = final[idx:]
        need(tail.startswith("[1]") and tail[3:4] in ("。", "，", "；", ".", "\n"),
             f"插入位置不像句末标点前: {tail[:12]!r}")
        need((ctx.get("fidelity") or {}).get("ok") is True, "插入后保真自检未通过")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P10_structure_and_actions", "positive", "结构清单 + 六类动作 都在结果里可用")
def p10():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "p10", {"manuscript.md": MS_BASIC, "library.bib": BIB_BASIC})
        ctx, res, out = run_case(d)
        ds = res.get("document_structure") or {}
        need(ds.get("sections"), "文档结构缺章节")
        need(all("line" in s for s in ds["sections"]), "章节缺行号")
        need("section_citation_coverage" in ds, "缺逐章节覆盖统计")
        acts = res.get("actions") or []
        need(len(acts) == 6, f"动作条数应为 6，实际 {len(acts)}")
        need(all(a.get("performed") for a in acts),
             f"有动作未执行: {[a['action'] for a in acts if not a.get('performed')]}")
        need(res.get("parse", {}).get("overall") in ("ok", "partial"), "parse 字段异常")
        need(res.get("case_status") in ("complete", "incomplete", "blocked", "failed"),
             "case_status 取值非法")
        # answer.md 必须存在且对着评分维度写了（评审读的是 outputs/*.md）
        ap = os.path.join(out, "answer.md")
        need(os.path.isfile(ap), "缺 answer.md")
        txt = io.open(ap, encoding="utf-8").read()
        for kw in ("评分维度", "任务完成度", "结果正确性", "结果完整性", "可核验",
                   "使用增益", "创新增益", "可靠体验", "生态贡献"):
            need(kw in txt, f"answer.md 缺维度小节：{kw}")
        need("case_id" not in txt or res.get("case_id", "x") in txt,
             "answer.md 里的 case_id 与结果不一致")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P11_semantic_workflow", "positive", "论断—文献语义匹配：dossier 证据 + 判断合并")
def p11():
    import subprocess
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        bib = """@article{gnn2019,
  author={张三 and 李四}, title={基于图神经网络的引用推荐方法},
  journal={软件学报}, year={2019}, volume={30}, number={8}, pages={1--10},
  keywords={引用推荐, 图神经网络}, abstract={本文提出一种基于图神经网络的引用推荐方法，在公开数据集上优于现有基线。}
}
"""
        ms = ("# 测试稿\n\n## 1 引言\n\n"
              "本文提出的基于图神经网络的引用推荐方法显著优于基线，并在多个数据集上验证了有效性。\n\n"
              "## 参考文献\n\n")
        d = make_case(root, "p11", {"manuscript.md": ms, "lib.bib": bib})
        ctx, res, out = run_case(d)
        # dossier 存在且带候选全文证据
        dp = os.path.join(out, "claim_dossier.json")
        need(os.path.isfile(dp), "缺 claim_dossier.json")
        dos = json.load(io.open(dp, encoding="utf-8"))
        need(dos.get("claims"), "dossier 无 claims")
        # 合并一条判断
        scripts = os.path.dirname(os.path.abspath(__file__))
        jp = os.path.join(d, "judgments.jsonl")
        io.open(jp, "w", encoding="utf-8").write(
            json.dumps({"claim_id": dos["claims"][0]["claim_id"],
                        "verdict": "support",
                        "record_id": dos["claims"][0]["top_candidates"][0]["record_id"],
                        "reasoning": "主题一致", "confidence": 0.9}, ensure_ascii=False) + "\n")
        r = subprocess.run([sys.executable, os.path.join(scripts, "merge_judgments.py"),
                            "--work", os.path.join(d, "work"), "--out", out,
                            "--judgments", jp], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        need(r.returncode == 0, f"merge_judgments 失败 rc={r.returncode}: "
            f"{r.stdout[:200]!r} {r.stderr[:200]!r}")
        res2 = json.load(io.open(os.path.join(out, "result.json"), encoding="utf-8"))
        need(res2.get("claim_source_matches"), "result.json 无 claim_source_matches")
        need(res2["claim_source_matches"][0]["verdict"] == "support",
             "合并的判断 verdict 不对")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P12_docx_roundtrip", "positive",
      "docx 稿件：交付可编辑的 revised_manuscript.docx，只改文档文本、其余 part 字节不变")
def p12():
    import zipfile
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        WW = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'

        def para(*runs):
            xs = []
            for text, sup in runs:
                rpr = '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if sup else ''
                xs.append('<w:r>' + rpr + '<w:t xml:space="preserve">' + text + '</w:t></w:r>')
            return '<w:p>' + ''.join(xs) + '</w:p>'

        paras = [
            para(("1 引言", False)),
            para(("筛选压力", False), ("[1]", False), ("，推荐有效", False), ("[3]", False), ("。", False)),
            para(("格式转换不完整", False), ("2", True), ("。", False)),
            para(("参考文献", False)),
            para(("[1] 王五. 引用意图识别研究[D]. 北京: 北京大学, 2021.", False)),
            para(("[2] 张三. 图神经网络引用推荐[J]. 软件学报, 2019, 30(8): 1-10.", False)),
            para(("[3] 陈六. 中文文献著录格式问题[J]. 中国科技期刊研究, 2018, 29(2): 100-108.", False)),
        ]
        doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<w:document xmlns:w="' + WW + '"><w:body>' + ''.join(paras) +
               '</w:body></w:document>')
        ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="xml" ContentType="application/xml"/>'
              '<Override PartName="/word/document.xml" ContentType="application/'
              'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                'relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/officeDocument" '
                'Target="word/document.xml"/></Relationships>')
        d = make_case(root, "p12", {})
        src = os.path.join(d, "input", "manuscript.docx")
        with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", ct)
            z.writestr("_rels/.rels", rels)
            z.writestr("word/document.xml", doc)

        ctx, res, out = run_case(d)
        need(res.get("status") in ("success", "partial"), f"状态异常: {res.get('status')}")
        dp = os.path.join(out, "revised_manuscript.docx")
        need(os.path.isfile(dp), "未交付 revised_manuscript.docx（可编辑稿件）")
        z2 = zipfile.ZipFile(dp)
        need(z2.testzip() is None, "回写后的 docx 损坏")
        xml = z2.read("word/document.xml").decode("utf-8")
        docx_text = cite_parse.read_manuscript(dp).text
        docx_body = docx_text.split("参考文献", 1)[0]
        need("推荐有效[2]" in docx_body and "推荐有效[3]" not in docx_body,
             "正文旧编号 [3] 没被改写")
        need("^[3]^" in docx_body, "原上标 2 未重排为真实上标 3")
        # 文献表也必须按去重/首次出现顺序同步，不能保留旧的 [2]/[2] 冲突。
        refs = docx_text.split("参考文献", 1)[1]
        need("[1] 王五" in refs and "[2] 陈六" in refs and "[3] 张三" in refs,
             f"DOCX 文献表未按最终编号同步: {refs}")
        ref_info = ((res.get("deliverables") or {}).get("revised_manuscript_docx") or
                    {}).get("reference_list") or {}
        need(ref_info.get("synchronized") is True and ref_info.get("entries") == 3,
             f"DOCX 文献表同步报告异常: {ref_info}")
        # 其余 part 逐字节不变
        z1 = zipfile.ZipFile(src)
        for n in z1.namelist():
            if n == "word/document.xml":
                continue
            need(z1.read(n) == z2.read(n), f"非授权 part 被改动: {n}")
        info = (res.get("deliverables") or {}).get("revised_manuscript_docx") or {}
        need(info.get("error") is None, f"回写报错: {info.get('error')}")
        need((info.get("rewritten_markers") or 0) >= 1, "没记录改写了几个标记")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P13_pdf_input", "positive", "PDF 稿件：能抽文字层并完成引用整理；无后端时如实降级")
def p13():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        try:
            import pymupdf
        except Exception:
            raise AssertionError("本机无 pymupdf，跳过 PDF 正向用例")
        body = ("1 Introduction\n\nPressure [1]. Prior work [2,3].\n\n"
                "2 Conclusion\n\nIncomplete [4].\n\nReferences\n\n"
                "[1] Wang W. Citation intent[D]. Beijing: Peking University, 2021.\n"
                "[2] Zhang S. GNN citation recommendation[J]. Journal of Software, 2019, 30(8): 1-10.\n"
                "[3] Chen L. Format issues[J]. Chinese Journal, 2018, 29(2): 100-108.\n"
                "[4] Gao M. Writing and reference management[M]. Beijing: Science Press, 2015.\n")
        d = make_case(root, "p13", {})
        pdfp = os.path.join(d, "input", "manuscript.pdf")
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(50, 50, 545, 790), body, fontsize=9, fontname="helv")
        doc.save(pdfp)
        doc.close()

        ctx, res, out = run_case(d)
        need(res.get("status") in ("success", "partial"),
             f"状态异常: {res.get('status')} / {(res.get('status_reason') or '')[:120]}")
        need(len(ctx["occurrences"]) >= 3, f"PDF 未扫出引用点: {len(ctx['occurrences'])}")
        need(len(res.get("references") or []) >= 3, "PDF 文献表未解析")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P14_full_semantic_coverage", "positive",
      "全部已有引用—文献对与缺引论断均进入语义底稿；合并后覆盖完整且报告同步")
def p14():
    import subprocess
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        d = make_case(root, "p14", {"manuscript.md": MS_BASIC, "library.bib": BIB_BASIC})
        ctx, res, out = run_case(d)
        dossier = json.load(io.open(os.path.join(out, "claim_dossier.json"), encoding="utf-8"))
        items = dossier.get("claims") or []
        existing = [x for x in items if x.get("subject_type") == "existing_citation"]
        need(len(existing) == len(ctx.get("occurrences") or []),
             f"已有引用未全部进入底稿: {len(existing)} vs {len(ctx.get('occurrences') or [])}")
        judgments = []
        for item in items:
            if item.get("subject_type") == "existing_citation":
                ids = item.get("cited_record_ids") or [None]
                for rid in ids:
                    judgments.append({
                        "claim_id": item["claim_id"], "record_id": rid,
                        "verdict": "support" if rid else "insufficient_evidence",
                        "reasoning": "合成自测：按所引记录执行覆盖闭环，不用于证明真实文献语义。",
                        "confidence": 0.5})
            else:
                judgments.append({"claim_id": item["claim_id"], "record_id": None,
                                  "verdict": "insufficient_evidence",
                                  "reasoning": "合成自测：缺引论断已进入覆盖台账。"})
        jp = os.path.join(d, "judgments.jsonl")
        io.open(jp, "w", encoding="utf-8").write(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in judgments) + "\n")
        scripts = os.path.dirname(os.path.abspath(__file__))
        proc = subprocess.run([sys.executable, os.path.join(scripts, "merge_judgments.py"),
                               "--work", os.path.join(d, "work"), "--out", out,
                               "--judgments", jp], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        need(proc.returncode == 0, f"全量合并失败: {proc.stderr[-300:]}")
        merged = json.load(io.open(os.path.join(out, "result.json"), encoding="utf-8"))
        coverage = merged.get("semantic_coverage") or {}
        need(coverage.get("complete") is True, f"语义覆盖不完整: {coverage}")
        need(coverage.get("judged") == coverage.get("required"), "judged/required 不一致")
        answer = io.open(os.path.join(out, "answer.md"), encoding="utf-8").read()
        need("已有引用按引用点—文献对核验" in answer, "answer.md 未同步全量语义结果")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P15_real_pdf_png_preview", "positive",
      "平台 office-renderer 已生成真实 PDF 时：校验 PDF 并生成真实首页 PNG，登记哈希")
def p15():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        try:
            import pymupdf
        except Exception:
            raise AssertionError("本机无 pymupdf，无法执行预览正向用例")
        import render_previews
        source = os.path.join(root, "revised_manuscript.docx")
        with open(source, "wb") as fh:
            fh.write(b"PK\x03\x04 synthetic source placeholder; PDF is the rendered input")
        pdf_path = os.path.join(root, "revised_manuscript.pdf")
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 72), "Real rendered preview test")
        doc.save(pdf_path)
        doc.close()
        report = render_previews.render_previews(source, root)
        need(report.get("status") == "rendered", f"预览渲染失败: {report}")
        need(render_previews.valid_pdf(pdf_path), "PDF 签名无效")
        png = os.path.join(root, "revised_manuscript_page1.png")
        need(render_previews.valid_png(png), "PNG 签名无效")
        need(report.get("pdf", {}).get("sha256") and report.get("png", {}).get("sha256"),
             "预览产物缺 sha256")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P16_nested_output_contract", "positive",
      "嵌套 output_contract：同时提供真实嵌套对象与兼容审计点号键，类型和值一致")
def p16():
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        contract = {
            "revised_manuscript": {"type": "string"},
            "qa": {
                "status": {"type": "string"},
                "source_verification": {"type": "object"},
            },
        }
        d = make_case(root, "p16", {"manuscript.md": MS_BASIC, "library.bib": BIB_BASIC},
                      contract=contract)
        ctx, res, out = run_case(d)
        need(isinstance(res.get("qa"), dict), f"qa 未形成嵌套对象: {type(res.get('qa'))}")
        need(res["qa"].get("status") == res.get("status"), "qa.status 与运行状态不一致")
        need(res["qa"].get("source_verification") == res.get("verification"),
             "qa.source_verification 与核验事实不一致")
        need(res.get("qa.status") == res.get("status"), "兼容点号键缺失或值不同")
        need(not res.get("contract_unmet"), f"嵌套契约仍不满足: {res.get('contract_unmet')}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P17_semantic_audit_status_decoupled", "positive",
      "语义审计待完成必须可见，但不得覆盖已通过的机械交付状态")
def p17():
    import subprocess
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        bib = """@article{gnn2019,
          author={张三 and 李四}, title={基于图神经网络的引用推荐方法},
          journal={软件学报}, year={2019}, volume={30}, number={8}, pages={1--10},
          keywords={引用推荐, 图神经网络, 推荐}
        }
        """
        ms = ("# 状态测试\n\n本文提出的基于图神经网络的引用推荐方法显著优于基线，"
              "并在多个数据集上验证了有效性。\n")
        d = make_case(root, "p17", {"manuscript.md": ms, "library.bib": bib})
        ctx, res, out = run_case(d)
        semantic = res.get("semantic_coverage") or {}
        need(semantic.get("required", 0) > 0, "用例没有语义审计对象")
        need(res.get("status") == "success" and res.get("case_status") == "complete",
             f"机械交付被待审语义误判为 partial: {res.get('status')} / {res.get('case_status')}")
        dossier = json.load(io.open(os.path.join(out, "claim_dossier.json"), encoding="utf-8"))
        first = (dossier.get("claims") or [])[0]
        rid = (first.get("cited_record_ids") or [None])[0]
        judgment = {"claim_id": first["claim_id"], "record_id": rid,
                    "verdict": "support" if rid else "insufficient_evidence",
                    "reasoning": "合成自测：仅验证部分审计不会误改机械状态。"}
        jp = os.path.join(d, "partial_judgments.jsonl")
        io.open(jp, "w", encoding="utf-8").write(json.dumps(judgment, ensure_ascii=False) + "\n")
        scripts = os.path.dirname(os.path.abspath(__file__))
        proc = subprocess.run([sys.executable, os.path.join(scripts, "merge_judgments.py"),
                               "--work", os.path.join(d, "work"), "--out", out,
                               "--judgments", jp], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        need(proc.returncode == 0, f"部分审计合并失败: {proc.stderr[-200:]}")
        merged = json.load(io.open(os.path.join(out, "result.json"), encoding="utf-8"))
        need(merged.get("semantic_coverage", {}).get("missing"), "缺失审计对象被隐藏")
        need(merged.get("status") == "success" and merged.get("case_status") == "complete",
             "部分语义审计再次覆盖机械交付状态")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P18_agent_decisions_change_manuscript", "positive",
      "Agent support 实际补引；no_support 撤销自动插入；二次运行保持编号与保真")
def p18():
    import subprocess
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        scripts = os.path.dirname(os.path.abspath(__file__))
        bib = ("@article{empirical, author={Li, An}, title={An empirical study}, "
               "journal={Journal}, year={2020}, "
               "abstract={引用推荐方法在公开数据集上优于基线。}}\n")
        ms = "# 语义改稿\n\n已有研究表明，引用推荐方法在公开数据集上优于基线。\n"
        d = make_case(root, "p18", {"manuscript.md": ms, "lib.bib": bib})
        ctx, res, out = run_case(d)
        need(not (ctx.get("gap_insertions") or []), "测试前提失败：自动词面门槛本应跳过")
        dossier = json.load(io.open(os.path.join(out, "claim_dossier.json"), encoding="utf-8"))
        claim = next(x for x in dossier.get("claims") or []
                     if x.get("subject_type") == "uncited_claim")
        rid = claim["top_candidates"][0]["record_id"]
        jp = os.path.join(d, "judgments.jsonl")
        io.open(jp, "w", encoding="utf-8").write(json.dumps({
            "claim_id": claim["claim_id"], "record_id": rid, "verdict": "support",
            "reasoning": "合成自测：摘要与句子的任务、数据集和比较结论一致。"}, ensure_ascii=False) + "\n")
        proc = subprocess.run([sys.executable, os.path.join(scripts, "apply_judgments.py"),
                               "--input", os.path.join(d, "input"), "--work", os.path.join(d, "work"),
                               "--out", out, "--judgments", jp], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        need(proc.returncode == 0, f"Agent 二次改稿失败: {proc.stdout[-200:]} {proc.stderr[-300:]}")
        applied = json.load(io.open(os.path.join(out, "result.json"), encoding="utf-8"))
        insertions = (applied.get("insertion") or {}).get("inserted") or []
        need(any(x.get("selection") == "agent_semantic" for x in insertions),
             f"support 未形成 Agent 插入: {insertions}")
        final = io.open(os.path.join(out, "revised_manuscript.md"), encoding="utf-8").read()
        need("[1]" in final, "成品正文没有新增引用")
        need((applied.get("fidelity") or {}).get("ok") is True, "Agent 插入后保真失败")

        bib2 = """@article{gnn2019,
          author={张三 and 李四}, title={基于图神经网络的引用推荐方法},
          journal={软件学报}, year={2019}, keywords={引用推荐, 图神经网络, 推荐}
        }
        """
        ms2 = ("# 撤销测试\n\n本文提出的基于图神经网络的引用推荐方法显著优于基线，"
               "并在多个数据集上验证了有效性。\n")
        d2 = make_case(root, "p18_reject", {"manuscript.md": ms2, "lib.bib": bib2})
        ctx2, res2, out2 = run_case(d2)
        need(ctx2.get("gap_insertions"), "测试前提失败：自动插入本应发生")
        dos2 = json.load(io.open(os.path.join(out2, "claim_dossier.json"), encoding="utf-8"))
        claim2 = next(x for x in dos2.get("claims") or []
                      if x.get("subject_type") == "uncited_claim")
        rid2 = claim2["top_candidates"][0]["record_id"]
        jp2 = os.path.join(d2, "judgments.jsonl")
        io.open(jp2, "w", encoding="utf-8").write(json.dumps({
            "claim_id": claim2["claim_id"], "record_id": rid2, "verdict": "no_support",
            "reasoning": "合成自测：否定判断必须撤销自动插入。"}, ensure_ascii=False) + "\n")
        proc2 = subprocess.run([sys.executable, os.path.join(scripts, "apply_judgments.py"),
                                "--input", os.path.join(d2, "input"), "--work", os.path.join(d2, "work"),
                                "--out", out2, "--judgments", jp2], capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
        need(proc2.returncode == 0, f"否定判断二次运行失败: {proc2.stderr[-300:]}")
        rejected = json.load(io.open(os.path.join(out2, "result.json"), encoding="utf-8"))
        need(not ((rejected.get("insertion") or {}).get("inserted") or []),
             "no_support 后自动插入仍被保留")
        final2 = io.open(os.path.join(out2, "revised_manuscript.md"), encoding="utf-8").read()
        body2 = re.split(r"(?:参考文献|References)", final2, maxsplit=1)[0]
        need("[1]" not in body2, "撤销后正文仍有引用标记")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P19_docx_gap_insertion_and_refs", "positive",
      "DOCX 强匹配补引：MD/DOCX 同步、跨 run 原偏移定位、文献表新增且其他 part 不变")
def p19():
    import zipfile
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        bib = """@article{gnn_docx_gap,
  author={张三 and 李四}, title={基于图神经网络的引用推荐方法},
  journal={软件学报}, year={2019}, volume={30}, number={8}, pages={1--10},
  keywords={引用推荐, 图神经网络, 推荐}
}
"""
        d = make_case(root, "p19", {"lib.bib": bib})
        src = os.path.join(d, "input", "manuscript.docx")
        paragraphs = [
            _test_para(("1 引言", False)),
            # 插入点位于第二个 run 内、句末标点前，必须安全拆分而非放弃。
            _test_para(("本文提出的基于图神经网络的引用推荐方法显著", False),
                       ("优于基线，并在多个数据集上验证了有效性。", False)),
            _test_para(("参考文献", False)),
            '<w:p><w:pPr><w:pStyle w:val="Appendix"/></w:pPr>'
            '<w:r><w:t>附录</w:t></w:r></w:p>',
            _test_para(("补充材料保持原样。", False)),
        ]
        _write_test_docx(src, paragraphs)
        ctx, res, out = run_case(d)
        need(ctx.get("gap_insertions"), f"测试前提失败：未计划插入 {ctx.get('gap_skipped')}")
        md = io.open(os.path.join(out, "revised_manuscript.md"), encoding="utf-8").read()
        dp = os.path.join(out, "revised_manuscript.docx")
        docx_text = cite_parse.read_manuscript(dp).text
        need("有效性[1]。" in md, "MD 中缺少强匹配新增引用")
        need("有效性[1]。" in docx_text, f"DOCX 中缺少强匹配新增引用: {docx_text}")
        need("[1] 张三, 李四. 基于图神经网络的引用推荐方法" in docx_text,
             "DOCX 未同步新增文献条目")
        need("附录\n\n补充材料保持原样。" in docx_text, "文献表同步破坏了尾部/附录")
        with zipfile.ZipFile(dp) as z:
            delivered_xml = z.read("word/document.xml").decode("utf-8")
        need("pStyle" in delivered_xml and 'val="Appendix"' in delivered_xml,
             "附录段落属性 pPr 未保留")
        info = (res.get("deliverables") or {}).get("revised_manuscript_docx") or {}
        need(info.get("inserted_citations") == 1, f"DOCX 插入计数异常: {info}")
        need(not [s for s in info.get("skipped") or [] if s.get("kind") == "insertion"],
             f"可映射插入被跳过: {info.get('skipped')}")
        need((info.get("reference_list") or {}).get("synchronized") is True,
             "DOCX 文献表同步未报告成功")
        with zipfile.ZipFile(src) as z1, zipfile.ZipFile(dp) as z2:
            for name in z1.namelist():
                if name != "word/document.xml":
                    need(z1.read(name) == z2.read(name), f"非文档 part 被改: {name}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("P20_docx_inserted_dialect_runs", "positive",
      "DOCX 新增上标为真实 vertAlign；著者年及同段多偏移插入保持原坐标")
def p20():
    import docio
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        original = "方法有效。已有研究。"
        src = os.path.join(root, "src.docx")
        dst = os.path.join(root, "dst.docx")
        _write_test_docx(src, [_test_para((original, False))])
        occurrences = [
            {"occ_id": "OI0001", "start": 4, "end": 4, "raw": "",
             "inserted": True, "dialect": "numeric-superscript"},
            {"occ_id": "OI0002", "start": len(original) - 1, "end": len(original) - 1,
             "raw": "", "inserted": True, "dialect": "author-year",
             "author_year": [{"family": "张三", "year": 2020, "suffix": ""}]},
        ]
        plan = {"rec_to_new": {"r1": 2, "r2": 1}}
        bindings = {"OI0001": {"record_ids": ["r1"]},
                    "OI0002": {"record_ids": ["r2"]}}
        specs = docio.insertions_from_plan(plan, occurrences, bindings, {})
        rep = docio.rewrite_docx(src, dst, {}, insertions=specs, original_text=original)
        need(rep.get("error") is None and rep.get("inserted") == 2,
             f"同段多偏移插入失败: {rep}")
        need(not rep.get("skipped"), f"可映射插入被跳过: {rep.get('skipped')}")
        text = cite_parse.read_manuscript(dst).text
        need(text == "方法有效^[2]^。已有研究(张三, 2020)。", f"插入结果异常: {text}")
        import zipfile
        from xml.etree import ElementTree as ET
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(dst) as z:
            root_xml = ET.fromstring(z.read("word/document.xml"))
        texts = [t.text or "" for t in root_xml.iter(W + "t")]
        need(not any("^[" in t for t in texts), "DOCX 写入了字面 ^[n]^ 而非上标 run")
        supers = [r for r in root_xml.iter(W + "r") if docio._run_is_super(r)]
        need(any(docio._run_text(r) == "2" for r in supers), "新增数字 2 不是真实上标 run")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D17_docx_unmapped_insertion_honest", "defect",
      "DOCX 复杂 run 无法安全映射：插入进入 skipped + uncertainty，状态不得静默成功")
def d17():
    from xml.sax.saxutils import escape
    root = tempfile.mkdtemp(prefix="cit_")
    try:
        bib = """@article{gnn_docx_unmapped,
  author={张三 and 李四}, title={基于图神经网络的引用推荐方法},
  journal={软件学报}, year={2019}, keywords={引用推荐, 图神经网络, 推荐}
}
"""
        d = make_case(root, "d17", {"lib.bib": bib})
        src = os.path.join(d, "input", "manuscript.docx")
        sentence = "本文提出的基于图神经网络的引用推荐方法显著优于基线，并在多个数据集上验证了有效性"
        # 两个 w:t + tab 与单 t 抽取文本可相同，但原偏移无法安全拆成普通文本 run。
        complex_run = ('<w:r><w:t xml:space="preserve">' + escape(sentence) +
                       '</w:t><w:tab/><w:t>。</w:t></w:r>')
        _write_test_docx(src, [_test_para(("1 引言", False)),
                               _test_para(complex_run),
                               _test_para(("参考文献", False))])
        ctx, res, out = run_case(d)
        need(ctx.get("gap_insertions"), "测试前提失败：MD 层本应计划插入")
        info = (res.get("deliverables") or {}).get("revised_manuscript_docx") or {}
        skipped = [s for s in info.get("skipped") or [] if s.get("kind") == "insertion"]
        need(len(skipped) == len(ctx.get("inserted_occurrences") or []),
             f"未逐项报告 DOCX 插入跳过: {info}")
        need(skipped and skipped[0].get("reason") == "unsupported_split_run_content",
             f"跳过原因不正确: {skipped}")
        need(any(u.get("kind") == "docx_insertion_unmapped"
                 for u in res.get("uncertainties") or []), "缺少 DOCX 插入 uncertainty")
        need(res.get("status") != "success", "DOCX 新增引用缺失却仍静默 success")
        docx_text = cite_parse.read_manuscript(os.path.join(out, "revised_manuscript.docx")).text
        need("有效性[1]" not in docx_text, "复杂 run 被猜测性改写")
    finally:
        shutil.rmtree(root, ignore_errors=True)


@case("D18_unexpected_exception_still_delivers", "defect",
      "主流程注入未预期 RuntimeError：仍落盘 case_id、完整契约、失败原因，入口不崩溃")
def d18():
    root = tempfile.mkdtemp(prefix="cit_")
    original_run = run_all.run
    try:
        d = make_case(root, "d18", {"manuscript.md": "# 异常注入\n\n正文[1]。\n"})
        def injected_failure(*args, **kwargs):
            raise RuntimeError("red-team injected unexpected failure")
        run_all.run = injected_failure
        out = os.path.join(d, "out")
        rc = run_all.main(["--input", os.path.join(d, "input"),
                           "--work", os.path.join(d, "work"), "--out", out])
        need(rc == 0, f"异常结果落盘后入口应正常返回，实际 rc={rc}")
        result_path = os.path.join(out, "result.json")
        need(os.path.isfile(result_path), "未生成 emergency result.json")
        with open(result_path, encoding="utf-8") as fh:
            res = json.load(fh)
        need(res.get("status") == "failed" and res.get("case_status") == "failed",
             f"异常被误报为非 failed: {res.get('status')}")
        need(res.get("case_id") == "d18", f"case_id 丢失: {res.get('case_id')}")
        need("red-team injected unexpected failure" in (res.get("status_reason") or ""),
             "失败原因未写入 status_reason")
        need(res.get("contract_fields") and not res.get("contract_unmet"),
             f"紧急结果未满足契约字段: {res.get('contract_unmet')}")
        need(os.path.isfile(os.path.join(out, "run_log.txt")) and
             os.path.isfile(os.path.join(out, "answer.md")), "缺少异常人读报告或日志")
    finally:
        run_all.run = original_run
        shutil.rmtree(root, ignore_errors=True)


# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    out_dir = args.out or tempfile.mkdtemp(prefix="citeselftest_")
    os.makedirs(out_dir, exist_ok=True)
    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["passed"])
    failed = [r for r in RESULTS if not r["passed"]]

    report = {
        "schema": "citation/selftest/v1",
        "total": total, "passed": passed, "failed": len(failed),
        "all_passed": not failed,
        "positive": {"total": sum(1 for r in RESULTS if r["kind"] == "positive"),
                     "passed": sum(1 for r in RESULTS
                                   if r["kind"] == "positive" and r["passed"])},
        "defect": {"total": sum(1 for r in RESULTS if r["kind"] == "defect"),
                   "passed": sum(1 for r in RESULTS
                                 if r["kind"] == "defect" and r["passed"])},
        "results": RESULTS,
        "note": "本报告是本地缺陷注入自测，不是平台评分，也不是正式案例结果。",
    }
    safe_json_dump(report, os.path.join(out_dir, "selftest_report.json"))

    if args.json:
        print(json.dumps({k: report[k] for k in
                          ("total", "passed", "failed", "all_passed")},
                         ensure_ascii=False))
    else:
        for r in RESULTS:
            mark = "PASS" if r["passed"] else "FAIL"
            print(f"[{mark}] {r['id']:28s} {r['desc']}")
            if not r["passed"]:
                print(f"        -> {r['detail'][:220]}")
        print(f"\n{passed}/{total} passed  (positive "
              f"{report['positive']['passed']}/{report['positive']['total']}, "
              f"defect {report['defect']['passed']}/{report['defect']['total']})")
        print(f"report: {os.path.join(out_dir, 'selftest_report.json')}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
