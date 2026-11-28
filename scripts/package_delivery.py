"""Package source/build artifacts only; runtime media and secrets are excluded."""
import hashlib
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {'node_modules', '.venv', '__pycache__', '.pytest_cache', '.git',
            'data', 'secrets', 'test-results', 'playwright-report', '.vite', 'dist-qa'}
SUFFIXES = {'.zip', '.log', '.db', '.sqlite3', '.sqlite', '.sqlite3-wal', '.sqlite3-shm', '.dpapi', '.pyc', '.tmp', '.part', '.mp4', '.pem', '.key', '.pfx', '.p12'}


def allowed(path):
    relative = path.relative_to(ROOT)
    return (path.is_file() and not path.is_symlink() and not EXCLUDED.intersection(relative.parts)
            and path.suffix.lower() not in SUFFIXES
            # Package checksums are sidecars, never self-referential archive input.
            and not path.name.startswith('delivery-')
            and (not path.name.startswith('.env') or path.name == '.env.example'))


def package(target, paths, prefix, extra=None):
    manifest = []
    with ZipFile(target, 'w', ZIP_DEFLATED) as archive:
        for path in sorted(set(paths)):
            if not allowed(path):
                continue
            name = path.relative_to(ROOT).as_posix()
            payload = path.read_bytes()
            archive.writestr(prefix + '/' + name, payload)
            manifest.append(hashlib.sha256(payload).hexdigest() + '  ' + name)
        if extra:
            archive.writestr(prefix + '/README_UI.md', extra)
        archive.writestr(prefix + '/MANIFEST_SHA256.txt', '\n'.join(manifest) + '\n')
    with ZipFile(target) as archive:
        assert archive.testzip() is None
        assert not any('/data/' in n or n.endswith('.dpapi') or n.endswith('/.env') for n in archive.namelist())
    return {'file': str(target), 'bytes': target.stat().st_size,
            'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}


if __name__ == '__main__':
    import json
    import argparse
    import re
    from datetime import datetime, timezone, timedelta
    parser = argparse.ArgumentParser()
    parser.add_argument('--label', default='Workbench-' + datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d'))
    label = parser.parse_args().label
    if not re.fullmatch(r'[A-Za-z0-9-]{1,80}', label):
        parser.error('label must contain only letters, numbers and hyphens')
    source = [ROOT / n for n in ('README.md', 'AGENTS.md', '.gitignore', '.env.example', 'conftest.py')]
    for directory in ('backend', 'frontend', 'docs', 'handoff', 'scripts', 'tools', 'tests'):
        source.extend((ROOT / directory).rglob('*'))
    complete = package(ROOT.parent / f'FrameForge-Studio-{label}.zip', source, ROOT.name)
    ui = package(ROOT.parent / f'FrameForge-UI-{label}.zip', (ROOT / 'frontend').rglob('*'),
                 'frameforge-ui', '# FrameForge UI source and build\n\nReact + TypeScript + Vite. Run npm install and npm run dev in frontend.\nBusiness actions require the separate backend at 127.0.0.1:8765.\nThis archive contains no backend, user data or model credentials.\n')
    print(json.dumps({'complete': complete, 'ui': ui}, indent=2))
