// @ts-expect-error plain ESM helper script (no types)
import { makeDemoMedia } from './make-demo-media.mjs';

/** Demo media for the Screening Room E2E (cached in e2e/media/). */
export default function globalSetup() {
  makeDemoMedia();
}
