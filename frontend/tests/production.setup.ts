import {existsSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

export default function setup() {
  const root = fileURLToPath(new URL('../../', import.meta.url));
  const executable = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python';
  const candidates = [
    process.env.VIRTUAL_ENV && join(process.env.VIRTUAL_ENV, executable),
    join(root, '.venv', executable),
    join(root, 'backend', '.venv', executable),
  ];
  const python = process.env.FRAMEFORGE_QA_PYTHON
    || candidates.find((candidate): candidate is string => !!candidate && existsSync(candidate))
    || 'python';
  try {
    execFileSync(python, [
      fileURLToPath(new URL('./production_media.py', import.meta.url)),
      join(root, 'backend/app/production/qa'),
    ], {stdio: 'inherit', timeout: 60_000});
  } catch (cause) {
    throw new Error('Production fixtures require Python with Pillow and imageio-ffmpeg. Set FRAMEFORGE_QA_PYTHON to that interpreter.', {cause});
  }
}
