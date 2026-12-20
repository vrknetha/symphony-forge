import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
export const timingsFile = new URL('../test-timings.json', import.meta.url);

export function timingKey(file) {
  return relative(root, file).replaceAll('\\', '/');
}

export function readTimings(file = timingsFile) {
  try {
    return JSON.parse(readFileSync(file, 'utf8')) ?? {};
  } catch {
    return {};
  }
}

export function place(files, timings, index, count) {
  const groups = Array.from({ length: count }, () => ({ files: [], time: 0 }));
  const timed = [];
  const untimed = [];
  for (const file of [...files].sort()) {
    const time = timings[file];
    if (Number.isFinite(time) && time > 0) timed.push({ file, time });
    else untimed.push({ file, hash: createHash('sha256').update(file).digest().readUInt32BE() });
  }
  for (const { file, time } of timed.sort((a, b) => b.time - a.time)) {
    const group = groups.reduce((least, next) => next.time < least.time ? next : least);
    group.files.push(file);
    group.time += time;
  }
  for (const { file, hash } of untimed.sort((a, b) => a.hash - b.hash)) {
    const group = groups.find(group => !group.files.length) ?? groups[hash % count];
    group.files.push(file);
  }
  return groups[index - 1].files;
}
