#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render genuine PDF/PNG previews for an editable Office deliverable.

Usage:
    python3 /skills/weekly-skill/scripts/render_previews.py \
        --source /app/output/revised_manuscript.docx --out /app/output

The script never converts plain text into a pretend Office preview. It uses an
existing PDF produced by the platform office-renderer when present, otherwise
LibreOffice. The first PDF page is rasterized with PyMuPDF or pdftoppm. Every
success/failure is recorded in preview_report.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_record(path, out_dir):
    return {
        "path": os.path.relpath(path, out_dir).replace(os.sep, "/"),
        "bytes": os.path.getsize(path),
        "sha256": sha256_file(path),
    }


def valid_pdf(path):
    if not os.path.isfile(path) or os.path.getsize(path) < 8:
        return False
    with open(path, "rb") as fh:
        return fh.read(5) == b"%PDF-"


def valid_png(path):
    if not os.path.isfile(path) or os.path.getsize(path) < 24:
        return False
    with open(path, "rb") as fh:
        return fh.read(8) == b"\x89PNG\r\n\x1a\n"


def run_command(command, timeout):
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        return {
            "returncode": proc.returncode,
            "stdout_tail": (proc.stdout or "")[-1000:],
            "stderr_tail": (proc.stderr or "")[-1000:],
            "error": None if proc.returncode == 0 else "renderer_returned_nonzero",
        }
    except subprocess.TimeoutExpired:
        return {"returncode": None, "stdout_tail": "", "stderr_tail": "",
                "error": f"renderer_timeout_{timeout}s"}
    except Exception as exc:
        return {"returncode": None, "stdout_tail": "", "stderr_tail": "",
                "error": f"{type(exc).__name__}: {exc}"}


def office_to_pdf(source, pdf_path, timeout):
    if valid_pdf(pdf_path) and os.path.getmtime(pdf_path) >= os.path.getmtime(source):
        return {"backend": "platform_office_renderer_existing_pdf", "command": None,
                "returncode": 0, "error": None}
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        stale = valid_pdf(pdf_path)
        return {"backend": None, "command": None, "returncode": None,
                "error": ("stale_existing_pdf_and_no_office_renderer: regenerate the PDF from the current DOCX"
                          if stale else
                          "no_office_renderer: provide the PDF with the platform office-renderer, then rerun this script")}
    profile = tempfile.mkdtemp(prefix="citation_lo_profile_")
    try:
        profile_uri = "file:///" + profile.replace(os.sep, "/").lstrip("/")
        command = [executable, "--headless", "--nologo", "--nolockcheck",
                   "--nodefault", "--nofirststartwizard",
                   "-env:UserInstallation=" + profile_uri,
                   "--convert-to", "pdf", "--outdir", os.path.dirname(pdf_path), source]
        result = run_command(command, timeout)
        result["command"] = [os.path.basename(executable), "--headless", "--convert-to", "pdf"]
        result["backend"] = "libreoffice"
        if not valid_pdf(pdf_path):
            result["error"] = result["error"] or "office_renderer_did_not_produce_valid_pdf"
        return result
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def pdf_to_png(pdf_path, png_path, timeout):
    try:
        import pymupdf
        doc = pymupdf.open(pdf_path)
        if doc.page_count < 1:
            doc.close()
            return {"backend": "pymupdf", "error": "pdf_has_no_pages"}
        page = doc.load_page(0)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
        pix.save(png_path)
        pages = doc.page_count
        doc.close()
        if valid_png(png_path):
            return {"backend": "pymupdf", "error": None, "pdf_pages": pages}
        return {"backend": "pymupdf", "error": "png_validation_failed",
                "pdf_pages": pages}
    except ImportError:
        pass
    except Exception as exc:
        pymupdf_error = f"pymupdf: {type(exc).__name__}: {exc}"
    else:
        pymupdf_error = "pymupdf_unavailable"

    executable = shutil.which("pdftoppm")
    if not executable:
        return {"backend": None, "error": "no_pdf_rasterizer: " + pymupdf_error}
    prefix = png_path[:-4] if png_path.lower().endswith(".png") else png_path
    command = [executable, "-f", "1", "-singlefile", "-png", "-r", "120",
               pdf_path, prefix]
    result = run_command(command, timeout)
    result["command"] = [os.path.basename(executable), "-f", "1", "-singlefile", "-png"]
    result["backend"] = "pdftoppm"
    if not valid_png(png_path):
        result["error"] = result["error"] or "pdf_rasterizer_did_not_produce_valid_png"
    return result


def render_previews(source, out_dir, timeout=120):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(source))[0]
    pdf_path = os.path.join(out_dir, base + ".pdf")
    png_path = os.path.join(out_dir, base + "_page1.png")
    report = {
        "schema": "citation/rendered_preview/v1",
        "source": os.path.basename(source),
        "source_sha256": sha256_file(source) if os.path.isfile(source) else None,
        "status": "failed",
        "pdf": None,
        "png": None,
        "errors": [],
    }
    if not os.path.isfile(source):
        report["errors"].append("source_missing")
    elif os.path.splitext(source)[1].lower() not in (".docx", ".doc", ".odt", ".pptx", ".odp"):
        report["errors"].append("source_is_not_an_editable_office_document")
    else:
        office = office_to_pdf(source, pdf_path, timeout)
        report["office_render"] = office
        if valid_pdf(pdf_path):
            report["pdf"] = file_record(pdf_path, out_dir)
            raster = pdf_to_png(pdf_path, png_path, timeout)
            report["raster_render"] = raster
            if valid_png(png_path):
                report["png"] = file_record(png_path, out_dir)
                report["status"] = "rendered"
            else:
                report["status"] = "pdf_only"
                report["errors"].append(raster.get("error") or "png_render_failed")
        else:
            report["errors"].append(office.get("error") or "pdf_render_failed")
    report_path = os.path.join(out_dir, "preview_report.json")
    with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    return report


def update_result(out_dir, report):
    """Register externally/automatically rendered previews in an existing result."""
    result_path = os.path.join(out_dir, "result.json")
    if not os.path.isfile(result_path):
        return
    with open(result_path, encoding="utf-8") as fh:
        result = json.load(fh)
    result.setdefault("deliverables", {})["rendered_previews"] = {
        "status": report.get("status"), "pdf": report.get("pdf"),
        "png": report.get("png"), "report": "preview_report.json",
        "errors": report.get("errors") or [],
    }
    uncertainties = [u for u in result.get("uncertainties") or []
                     if u.get("kind") != "preview_render_incomplete"]
    if report.get("status") != "rendered":
        uncertainties.append({
            "kind": "preview_render_incomplete",
            "detail": "DOCX 已交付，但真实 PDF/PNG 预览未完整生成；见 preview_report.json",
        })
    result["uncertainties"] = uncertainties
    names = {"preview_report.json"}
    if report.get("pdf"):
        names.add(report["pdf"]["path"])
    if report.get("png"):
        names.add(report["png"]["path"])
    artifacts = [a for a in result.get("artifacts") or [] if a.get("path") not in names]
    for name in sorted(names):
        path = os.path.join(out_dir, name)
        if os.path.isfile(path):
            artifacts.append(file_record(path, out_dir))
    result["artifacts"] = artifacts
    with open(result_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render and validate real Office PDF/PNG previews")
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args(argv)
    report = render_previews(args.source, args.out, timeout=args.timeout)
    update_result(args.out, report)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report.get("status") == "rendered" else 1


if __name__ == "__main__":
    raise SystemExit(main())
