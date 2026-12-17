"""Download pinned public CET documents; never execute downloaded material."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import sys
import time

import requests

ROOT = Path(__file__).resolve().parents[1]


def fetch_one(item, destination, direct=False):
    target = (destination / item["path"]).resolve()
    if not target.is_relative_to(destination.resolve()):
        raise ValueError("Source path escapes destination")
    expected = item["sha"]
    size = item["size"]

    def valid(path):
        if not path.is_file() or path.stat().st_size != size:
            return False
        digest = hashlib.sha1(f"blob {size}\0".encode())
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest() == expected

    if valid(target):
        return {"path": item["path"], "status": "cached", "size": size}
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    if valid(temporary):
        temporary.replace(target)
        return {"path": item["path"], "status": "downloaded", "size": size}
    with requests.Session() as session:
        session.trust_env = not direct
        for attempt in range(5):
            try:
                offset = temporary.stat().st_size if temporary.is_file() else 0
                if offset >= size:
                    temporary.unlink(missing_ok=True)
                    offset = 0
                headers = {"Range": f"bytes={offset}-"} if offset else {}
                with session.get(item["url"], headers=headers, stream=True, timeout=(20, 90)) as response:
                    response.raise_for_status()
                    if offset and response.status_code == 206:
                        if not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                            raise ValueError("Unexpected partial-content range")
                    else:
                        offset = 0  # Server ignored Range: replace, never append the full body.
                    total = offset
                    with temporary.open("ab" if offset else "wb") as output:
                        for chunk in response.iter_content(256 * 1024):
                            total += len(chunk)
                            if total > size:
                                raise ValueError("Unexpected document size")
                            output.write(chunk)
                    if total != size:
                        raise ValueError("Incomplete download; retained bytes for resume")
                    if not valid(temporary):
                        temporary.unlink(missing_ok=True)
                        raise ValueError("Downloaded document failed source hash verification")
                    temporary.replace(target)
                    return {"path": item["path"], "status": "downloaded", "size": size}
            except (requests.RequestException, OSError, ValueError) as exc:
                if temporary.is_file() and temporary.stat().st_size > size:
                    temporary.unlink(missing_ok=True)
                if attempt == 4:
                    return {"path": item["path"], "status": "failed", "error": type(exc).__name__}
                time.sleep(attempt + 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=ROOT / "knowledge/sources/cet46-public.json")
    parser.add_argument("--destination", type=Path, default=ROOT / "knowledge/raw")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--direct", action="store_true", help="Ignore proxy environment for this public download only")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    files = manifest["files"]
    results = []
    print(f"Downloading {len(files)} documents, {sum(f['size'] for f in files) / 1048576:.1f} MiB", flush=True)
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as executor:
        futures = [executor.submit(fetch_one, item, args.destination, args.direct) for item in files]
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            if len(results) % 10 == 0 or result["status"] == "failed" or len(results) == 1:
                print(f"{len(results)}/{len(files)} {result['status']}: {result['path']}", flush=True)
    report = {"repository": manifest["repository"], "commit": manifest["commit"], "results": results,
              "successful": sum(r["status"] != "failed" for r in results),
              "failed": sum(r["status"] == "failed" for r in results)}
    report_path = args.destination.parent / "download-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"successful": report["successful"], "failed": report["failed"]}), flush=True)
    return int(bool(report["failed"]))


if __name__ == "__main__":
    sys.exit(main())
