import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.knowledge_base import index_downloaded

if __name__ == "__main__":
    report = index_downloaded(progress=lambda message: print(message, flush=True))
    print(json.dumps({key: value for key, value in report.items() if key != "documents"}, ensure_ascii=False), flush=True)
