import { copyFile } from 'node:fs/promises';
await copyFile('../docs/ANTIGRAVITY_PARTICLES.md', 'starfield-kit/README.md');
await copyFile('../docs/starfield-example.html', 'starfield-kit/example.html');
