"""Launch the bundled application independently of the original workspace."""
from pathlib import Path
import json
import os
import runpy
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"


def rebase_library():
    """Update public source paths after the complete folder has been moved."""
    marker = APP / "knowledge/.folder-root.json"
    current = str(APP.resolve())
    previous = json.loads(marker.read_text(encoding="utf-8"))["app_root"] if marker.exists() else ""
    if previous == current:
        return

    def local_path(value):
        normalized = value.replace("\\", "/")
        for section in ("raw", "local"):
            anchor = "/knowledge/" + section + "/"
            if anchor in normalized:
                suffix = normalized.split(anchor, 1)[1]
                target = (APP / "knowledge" / section / suffix).resolve()
                if target.is_relative_to((APP / "knowledge" / section).resolve()):
                    return str(target)
        return value

    database = APP / "knowledge/index.sqlite3"
    if database.exists():
        with sqlite3.connect(database) as connection:
            rows = connection.execute("SELECT id,path FROM documents").fetchall()
            connection.executemany("UPDATE documents SET path=? WHERE id=?",
                                   [(local_path(path), record_id) for record_id, path in rows])
    coverage = APP / "knowledge/coverage.json"
    if coverage.exists():
        report = json.loads(coverage.read_text(encoding="utf-8"))
        for record in report.get("documents", []):
            if isinstance(record.get("path"), str):
                record["path"] = local_path(record["path"])
        temporary = coverage.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(coverage)
    marker.write_text(json.dumps({"app_root": current}, ensure_ascii=False), encoding="utf-8")


def run_script(name, *arguments):
    subprocess.run([sys.executable, "-E", "-s", "-B", str(APP / "scripts" / name), *arguments],
                   cwd=APP, check=True)


def main():
    os.chdir(APP)
    sys.path.insert(0, str(APP))
    rebase_library()
    operation = sys.argv[1] if len(sys.argv) > 1 else ""
    if operation == "--update":
        run_script("fetch_cet_corpus.py", "--direct")
        run_script("index_cet_corpus.py")
    elif operation == "--ocr":
        run_script("ocr_cet_corpus.py", "--workers", "4")
        run_script("index_cet_corpus.py")
    elif operation == "--check":
        import ssl
        import PyQt5.QtCore
        import pymupdf
        from core.knowledge_base import KnowledgeBase
        stats = KnowledgeBase().stats()
        with sqlite3.connect(APP / "knowledge/index.sqlite3") as connection:
            missing = sum(not Path(row[0]).is_file() for row in connection.execute("SELECT path FROM documents"))
        assert missing == 0, f"Missing source documents: {missing}"
        assert stats["documents"] > 0 and stats["chunks"] > 0, "Empty library"
        for required in ("lib/ffmpeg.exe", "lib/ffprobe.exe", "model/am/final.mdl",
                         "skills/cet-writing/SKILL.md", "skills/cet-translation/SKILL.md"):
            assert (APP / required).is_file(), f"Missing: {required}"
        print("FOLDER_CHECK_OK", flush=True)
        print(json.dumps({"python": sys.version.split()[0], "qt": PyQt5.QtCore.QT_VERSION_STR,
                          "library": stats, "missing_documents": missing}, ensure_ascii=False), flush=True)
    else:
        sys.argv = [str(APP / "main_gui.py"), *sys.argv[1:]]
        runpy.run_path(str(APP / "main_gui.py"), run_name="__main__")


if __name__ == "__main__":
    main()
