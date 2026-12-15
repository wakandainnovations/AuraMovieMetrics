#!/usr/bin/env node
/**
 * Demo media for the mock movie #1 (9240 s, like its mock runtime): a tiny test-pattern proxy
 * (160×90, 24 fps, keyframe every 2 s), thumbnail sprites + thumbs.vtt, synthetic waveform peaks and
 * four click-track "stems" (P06 mixer: FLAC, 8 kHz mono, mostly digital silence so a few MB).
 * Written to e2e/media/ (gitignored) and reused when present. Needs ffmpeg. ~30 s on an M3 Pro.
 *
 *   node e2e/make-demo-media.mjs [--force]
 */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const DURATION = 9240;
const OUT = join(dirname(fileURLToPath(import.meta.url)), 'media');
const DONE = join(OUT, '.complete');

export const STEMS = { dialogue: 880, music: 440, vocals: 660, other: 220 };

function makeStems(ff) {
  mkdirSync(join(OUT, 'stems'), { recursive: true });
  for (const [name, hz] of Object.entries(STEMS)) {
    const file = join(OUT, 'stems', `${name}.flac`);
    if (existsSync(file)) continue;
    ff(
      '-f', 'lavfi', '-i', `aevalsrc='0.3*sin(2*PI*${hz}*t)*lt(mod(t\\,1)\\,0.03)':s=8000:d=${DURATION}`,
      '-c:a', 'flac', '-sample_fmt', 's16', file,
    ); // prettier-ignore
  }
}

export function makeDemoMedia(force = false) {
  const ff = (...args) =>
    execFileSync('ffmpeg', ['-v', 'error', '-y', ...args], { stdio: 'inherit' });
  if (!force && existsSync(DONE)) {
    makeStems(ff);
    return OUT;
  }
  rmSync(OUT, { recursive: true, force: true });
  mkdirSync(join(OUT, 'sprites'), { recursive: true });
  console.log(`demo media: encoding a ${DURATION} s test pattern → ${OUT}`);
  ff(
    '-f', 'lavfi', '-i', `testsrc=size=160x90:rate=24:duration=${DURATION}`,
    '-f', 'lavfi', '-i', `sine=frequency=330:sample_rate=22050:duration=${DURATION}`,
    '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '40', '-g', '48', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-b:a', '24k', '-movflags', '+faststart', join(OUT, 'demo.mp4'),
  ); // prettier-ignore
  ff(
    '-skip_frame', 'nokey', '-i', join(OUT, 'demo.mp4'), '-an',
    '-vf', 'fps=1/2,tile=10x10', '-q:v', '6', '-start_number', '1', join(OUT, 'sprites', 'sprite_%03d.jpg'),
  ); // prettier-ignore
  const sheets = readdirSync(join(OUT, 'sprites'))
    .filter((f) => f.endsWith('.jpg'))
    .sort();
  const ts = (t) => new Date(t * 1000).toISOString().slice(11, 23);
  const lines = ['WEBVTT', ''];
  const count = Math.ceil(DURATION / 2);
  for (let i = 0; i < count && Math.floor(i / 100) < sheets.length; i++) {
    const p = i % 100;
    lines.push(`${ts(i * 2)} --> ${ts(Math.min(DURATION, i * 2 + 2))}`);
    lines.push(
      `${sheets[Math.floor(i / 100)]}#xywh=${(p % 10) * 160},${Math.floor(p / 10) * 90},160,90`,
      '',
    );
  }
  writeFileSync(join(OUT, 'sprites', 'thumbs.vtt'), lines.join('\n'));
  for (const [file, pps] of [
    ['waveform.json', 50],
    ['waveform_overview.json', 2],
  ]) {
    const n = DURATION * pps;
    const data = new Array(n * 2);
    for (let i = 0; i < n; i++) {
      const t = i / pps;
      const env =
        0.35 + 0.3 * Math.sin(t / 37) * Math.sin(t / 5.3) + (Math.sin(t * 1.7) > 0.97 ? 0.3 : 0);
      const a = Math.max(2, Math.min(127, Math.round(Math.abs(env) * 127)));
      data[2 * i] = -a;
      data[2 * i + 1] = a;
    }
    writeFileSync(join(OUT, file), JSON.stringify({
      version: 2, channels: 1, sample_rate: 16000, samples_per_pixel: 16000 / pps, bits: 8, length: n, data,
    })); // prettier-ignore
  }
  makeStems(ff);
  writeFileSync(DONE, new Date().toISOString());
  return OUT;
}

if (import.meta.url === `file://${process.argv[1]}`)
  makeDemoMedia(process.argv.includes('--force'));
