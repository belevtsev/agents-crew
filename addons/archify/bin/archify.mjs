// Keep the complete upstream tree in one installer-managed, verified file.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const expected = '5a50e2d3e0dff35dda30d6926e6fbb7439e30546ab9a8088fee0c3edc514febd';
const archive = new URL('../runtime.tar.gz', import.meta.url);

async function run(args) {
  if (Number(process.versions.node.split('.')[0]) < 18) {
    throw new Error('Archify requires Node.js 18 or newer.');
  }
  const bytes = readFileSync(archive);
  if (createHash('sha256').update(bytes).digest('hex') !== expected) {
    throw new Error('Archify runtime checksum mismatch. Check the installation before retrying.');
  }

  const dir = mkdtempSync(join(tmpdir(), 'agent-crew-archify-'));
  const signals = ['SIGHUP', 'SIGINT', 'SIGTERM'];
  let interruption;
  let child;

  function forward(signal) {
    interruption ??= signal;
    child?.kill(signal);
  }

  async function runChild(command, args, options, input) {
    child = spawn(command, args, options);
    let inputError;
    const finished = new Promise((resolve, reject) => {
      child.once('error', reject);
      child.once('close', resolve);
    });
    if (input) {
      child.stdin.on('error', (error) => {
        // If tar exits before reading the whole archive, its status explains why.
        if (error.code !== 'EPIPE') inputError = error;
      });
      child.stdin.end(input);
    }
    const status = await finished;
    child = undefined;
    if (inputError && !interruption) throw inputError;
    return status;
  }

  for (const signal of signals) process.on(signal, forward);
  try {
    const unpack = await runChild('tar', ['-xzf', '-', '-C', dir], {
      stdio: ['pipe', 'ignore', 'inherit'],
    }, bytes);
    if (interruption) return 1;
    if (unpack !== 0) throw new Error('Could not unpack the Archify runtime.');

    // Expose upstream instructions and notices without a second installation.
    if (args[0] === '--reference') {
      const file = args[1] ?? 'SKILL.md';
      if (args.length > 2 || !/^(?:SKILL\.md|LICENSE(?:-MIT)?|NOTICE|THIRD_PARTY_NOTICES\.md|(?:references|examples|schemas)\/[\w-][\w.-]*\.(?:md|json))$/.test(file)) {
        throw new Error('Specify an Archify reference, example, schema or license file.');
      }
      process.stdout.write(readFileSync(join(dir, file)));
      return 0;
    }

    // Preserve the caller's working directory and all argument boundaries.
    const status = await runChild(process.execPath, [join(dir, 'bin', 'archify.mjs'), ...args], {
      stdio: 'inherit', env: { ...process.env, ARCHIFY_UPDATE_CHECK_DISABLED: '1' },
    });
    return status ?? 1;
  } finally {
    rmSync(dir, { recursive: true, force: true });
    for (const signal of signals) process.off(signal, forward);
    if (interruption) process.kill(process.pid, interruption);
  }
}

try {
  process.exitCode = await run(process.argv.slice(2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
