import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

/** Parse, never import, the scheduled Python source. Parser failure refuses it. */
export function checkPythonCron(file: string): { ok: boolean; reason: string } {
  const parser = join(dirname(fileURLToPath(import.meta.url)), 'check-python-cron-auth.py');
  const result = spawnSync('python3', ['-I', parser, file], {
    encoding: 'utf8',
    timeout: 10_000,
    maxBuffer: 64 * 1024,
  });
  try {
    const parsed = JSON.parse(result.stdout) as { ok?: unknown; reason?: unknown };
    if (result.status === 0 && parsed.ok === true) return { ok: true, reason: '' };
    if (typeof parsed.reason === 'string') return { ok: false, reason: parsed.reason };
  } catch {
    // Missing Python, invalid output and timeouts all fail the scheduled route.
  }
  return { ok: false, reason: 'Python AST auth validation could not complete' };
}
