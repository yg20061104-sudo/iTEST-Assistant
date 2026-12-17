"""Build the single-file installer from a clean allowlist of application files."""
from pathlib import Path
import shutil
import struct
import sys
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


root = Path(__file__).resolve().parents[1]
stub, launcher, output = map(Path, sys.argv[1:])
payload = output.with_suffix('.payload.zip')
pending = output.with_suffix('.pending.exe')
app_dirs = ('core', 'gui', 'config', 'utils', 'chatgpt_plan', 'skills', 'scripts', 'model', 'lib')
trees = [root / 'runtime', *(root / 'app' / name for name in app_dirs)]
trees += [root / 'app/knowledge' / name for name in ('raw', 'ocr', 'sources')]
paths = [root / name for name in ('start.py', '使用说明.md')]
paths += list(root.glob('*.cmd'))
paths += [root / 'app' / name for name in ('LICENSE', 'main_gui.py', 'itest.ico')]
paths += [root / 'app/knowledge' / name for name in (
    'index.sqlite3', 'coverage.json', 'download-report.json', '覆盖报告.md')]
for tree in trees:
    if not tree.is_dir():
        raise FileNotFoundError(tree)
    paths.extend(path for path in tree.rglob('*') if path.is_file()
                 and '__pycache__' not in path.parts and path.suffix not in {'.pyc', '.pyo', '.part'})

with ZipFile(payload, 'w', ZIP_DEFLATED, compresslevel=1) as archive:
    archive.write(launcher, 'iTEST 助手.exe')
    for path in sorted(paths):
        kind = ZIP_STORED if path.suffix.lower() in {'.pdf', '.mp3', '.zip', '.whl', '.docx'} else ZIP_DEFLATED
        archive.write(path, path.relative_to(root).as_posix(), compress_type=kind)
print(f'Packed {len(paths) + 1} files', flush=True)

with pending.open('wb') as target, stub.open('rb') as header, payload.open('rb') as source:
    shutil.copyfileobj(header, target)
    shutil.copyfileobj(source, target, 1024 * 1024)
    target.write(struct.pack('<qQ', payload.stat().st_size, 0x49544553545A4950))
pending.replace(output)
payload.unlink()
print(f'{output.stat().st_size:,} bytes', flush=True)
