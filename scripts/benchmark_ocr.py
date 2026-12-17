"""Measure local OCR stages on one scanned page, without model API calls."""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts.ocr_cet_corpus as worker

if __name__ == "__main__":
    worker.initialize()
    import cv2
    import numpy as np
    import pymupdf
    from core.knowledge_base import ROOT
    source = ROOT / "knowledge/raw/四级真题/2022.06/真题PDF/cet4_2022_06_1.pdf"
    with pymupdf.open(source) as document:
        pixmap = document[0].get_pixmap(matrix=pymupdf.Matrix(1.7, 1.7), alpha=False, colorspace=pymupdf.csRGB)
    image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)[:, :, ::-1].copy()
    for threads in (1, 4):
        cv2.setNumThreads(threads)
        started = time.monotonic()
        result, parts = worker.ENGINE(image)
        print(json.dumps({"cv_threads": threads, "seconds": time.monotonic() - started,
                          "stages": parts, "lines": len(result or [])}), flush=True)
