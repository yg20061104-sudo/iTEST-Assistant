"""Offline OCR for missing text pages, cached by the unchanged source hash."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.knowledge_base import ROOT, pdf_page_text

ENGINE = None


def initialize():
    global ENGINE
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[name] = "1"
    import cv2
    cv2.setNumThreads(1)
    import pymupdf
    from rapidocr_onnxruntime import RapidOCR
    pymupdf.TOOLS.mupdf_display_errors(False)
    ENGINE = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1,
                      det_limit_side_len=1100, det_limit_type="max", text_score=0.55)


def recognize(path_value):
    import numpy as np
    import pymupdf
    path = Path(path_value)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    destination = ROOT / "knowledge/ocr" / (digest + ".json")
    if destination.exists():
        existing = json.loads(destination.read_text(encoding="utf-8"))
        if existing.get("source_sha256") == digest:
            return {"title": path.name, "status": "cached", "ocr_pages": len(existing["pages"])}
    started = time.monotonic()
    pages, errors = [], []
    with pymupdf.open(path) as document:
        for number, page in enumerate(document):
            if len("".join(pdf_page_text(page).split())) >= 40:
                continue
            try:
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(1.7, 1.7), alpha=False, colorspace=pymupdf.csRGB)
                image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)
                result, _ = ENGINE(image[:, :, ::-1])  # RapidOCR arrays use BGR.
                result = result or []
                text = "\n".join(item[1] for item in result)
                confidence = sum(float(item[2]) for item in result) / len(result) if result else 0
                pages.append({"page": number + 1, "text": text, "mean_confidence": confidence,
                              "low_confidence_lines": sum(float(item[2]) < 0.75 for item in result),
                              "accepted": confidence >= 0.65 and len("".join(text.split())) >= 40})
            except Exception as exc:
                errors.append({"page": number + 1, "error": type(exc).__name__})
    payload = {"source_sha256": digest, "engine": "rapidocr-onnxruntime-1.4.4", "pages": pages, "errors": errors}
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(destination)
    return {"title": path.name, "status": "recognized", "ocr_pages": len(pages),
            "accepted": sum(p["accepted"] for p in pages), "errors": len(errors),
            "seconds": round(time.monotonic() - started, 1)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    report = json.loads((ROOT / "knowledge/coverage.json").read_text(encoding="utf-8"))
    files = [item["path"] for item in report["documents"] if item["status"] in {"ocr_required", "partial"} and Path(item["path"]).suffix.lower() == ".pdf"]
    # Fill the missing CET4 year first, then the rest of the scanned collection.
    files.sort(key=lambda path: (not ("四级" in path and "2022" in path), path))
    if args.limit:
        files = files[:args.limit]
    print(f"Local OCR: {len(files)} PDFs, workers={args.workers}", flush=True)
    (ROOT / "knowledge/ocr").mkdir(parents=True, exist_ok=True)
    results = []
    with ProcessPoolExecutor(max_workers=max(1, min(args.workers, 8)), initializer=initialize) as executor:
        futures = {executor.submit(recognize, path): path for path in files}
        for future in as_completed(futures):
            try:
                value = future.result()
            except Exception as exc:
                value = {"title": Path(futures[future]).name, "status": "failed", "error": type(exc).__name__}
            results.append(value)
            print(f"{len(results)}/{len(files)} " + json.dumps(value, ensure_ascii=False), flush=True)
    (ROOT / "knowledge/ocr/report.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(int(any(item["status"] == "failed" for item in results)))
