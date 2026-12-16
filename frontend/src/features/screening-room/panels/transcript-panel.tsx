import { Locate, MessageSquareText, Music, Search, X } from 'lucide-react';
import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

import { Badge, IconButton, inputBase } from '@/components/ui';
import { speakerColor } from '@/design/speakers';
import { usePlaybackDerived, usePlayer } from '@/features/player/context';
import { formatFrameTimecode } from '@/features/player/timecode';
import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import {
  useSegments,
  useTranscript,
  utteranceText,
  type TranscriptResponse,
  type Utterance,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { languageName } from '@/lib/format';
import { useTheme } from '@/lib/theme';

import { useScreening } from '../context';
import { useScreeningPrefs } from '../prefs';
import { PanelEmpty } from '../rail';

/** Lowercase, Latin diacritics removed (so "vanakkam" finds "vaṇakkam"); Indic text unchanged. */
export function foldText(s: string): string {
  return s
    .normalize('NFKD')
    .toLowerCase()
    .replace(/[̀-ͯ᷀-᷿⃐-⃿]/g, '');
}

/** Lines whose original, romanized or English text contains `q` (folded). */
export function searchTranscript(items: Utterance[], q: string): Utterance[] {
  const needle = foldText(q.trim());
  if (!needle) return items;
  return items.filter((u) =>
    [u.text_original, u.text_roman, u.text_en].some((t) => t && foldText(t).includes(needle)),
  );
}

/** Index of the word being spoken at `t` in a line (−1 before the first word). */
export function wordAt(words: Utterance['words'], t: number): number {
  let lo = 0;
  let hi = words.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if ((words[mid]?.[0] ?? Infinity) <= t) {
      ans = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return ans;
}

/** The current line's words, highlighted as they are spoken (original language only). */
function KaraokeText({ u }: { u: Utterance }) {
  const k = usePlaybackDerived((t) => wordAt(u.words, t), 20, [u]);
  // words carry their own spacing (none in CJK); Indic and Latin words are space-joined
  return (
    <span lang={u.language ?? undefined}>
      {u.words.map((w, j) => (
        <span
          key={j}
          className={cn(
            'transition-colors duration-fast',
            j < k && 'text-ink',
            j === k && 'rounded-xs bg-accent/25 text-ink',
            j > k && 'text-ink-muted',
          )}
        >
          {j > 0 ? ' ' : ''}
          {w[2]}
        </span>
      ))}
    </span>
  );
}

function Highlight({ text, q }: { text: string; q: string }): ReactNode {
  const needle = foldText(q.trim());
  if (!needle) return text;
  // fold keeps the length for Latin + Indic in practice; fall back to plain text if not
  const folded = foldText(text);
  if (folded.length !== text.length) return text;
  const out: ReactNode[] = [];
  let at = 0;
  for (let i = folded.indexOf(needle); i >= 0; i = folded.indexOf(needle, i + needle.length)) {
    out.push(text.slice(at, i), <mark key={i}>{text.slice(i, i + needle.length)}</mark>);
    at = i + needle.length;
  }
  out.push(text.slice(at));
  return out;
}

interface LineProps {
  u: Utterance;
  lang: 'en' | 'original';
  current: boolean;
  color: string;
  q: string;
  fps: number;
  onSeek: (t: number) => void;
}

const TranscriptLine = memo(function TranscriptLine({
  u,
  lang,
  current,
  color,
  q,
  fps,
  onSeek,
}: LineProps) {
  const lyrics = u.kind === 'lyrics';
  const text = utteranceText(u, lang);
  const showKaraoke = current && !q && lang === 'original' && u.words.length > 0;
  const translated = lang === 'en' && u.text_en != null && u.language !== 'en';
  const lowConf = u.confidence != null && u.confidence < 0.45;
  const who = u.character ?? u.speaker;
  return (
    <li data-current={current || undefined}>
      <button
        type="button"
        onClick={() => onSeek(u.start_s)}
        aria-current={current || undefined}
        title={
          [
            translated ? `Original: ${u.text_original}` : u.text_roman,
            lowConf ? `Low recognition confidence (${Math.round((u.confidence ?? 0) * 100)}%)` : null,
          ]
            .filter(Boolean)
            .join('\n') || undefined
        }
        className={cn(
          'w-full rounded-md px-2 py-1 text-left text-xs transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60',
          current ? 'bg-accent/15 text-ink' : 'text-ink-muted hover:bg-surface-2',
        )}
      >
        <span className="tabular mr-2 font-mono text-2xs text-ink-subtle">
          {formatFrameTimecode(u.start_s, fps)}
        </span>
        {lyrics ? (
          <Music aria-label="Lyrics" className="mr-1 inline size-3 text-ink-subtle" />
        ) : (
          who && (
            <span className="mr-1 font-medium" style={{ color }}>
              {who}:
            </span>
          )
        )}
        <span className={cn('whitespace-pre-line', lyrics && 'italic', lowConf && 'underline decoration-ink-subtle decoration-dotted underline-offset-2')}>
          {showKaraoke ? (
            <KaraokeText u={u} />
          ) : (
            <span lang={translated ? 'en' : (u.language ?? undefined)}>
              <Highlight text={text} q={q} />
            </span>
          )}
        </span>
        {u.overlap && (
          <Badge tone="outline" size="sm" className="ml-1 align-middle">
            overlap
          </Badge>
        )}
        {lang === 'original' && u.text_roman && u.text_roman !== u.text_original && current && (
          <span className="mt-0.5 block text-2xs text-ink-subtle">{u.text_roman}</span>
        )}
      </button>
    </li>
  ); // prettier-ignore
});

function summary(t: TranscriptResponse, translated: boolean): string {
  const parts: string[] = [];
  if (t.asr_backend) parts.push(t.asr_backend.replace(/^mlx:|^faster:/, '').replace(/-mlx$/, ''));
  if (t.speakers.length) parts.push(`${t.speakers.length} speakers`);
  if (translated && t.translation_provider && t.translation_provider !== 'passthrough')
    parts.push(`English via ${t.translation_provider}`);
  const check = t.subtitle_check.find((c) => typeof c.wer === 'number');
  if (check) parts.push(`subtitle WER ${Math.round(Number(check.wer) * 100)}%`);
  return parts.join(' · ');
}

export function TranscriptPanel() {
  const { movieId, movie } = useScreening();
  const player = usePlayer();
  const theme = useTheme();
  const fps = movie?.fps ?? 24;
  const lang = useScreeningPrefs((s) => s.transcriptLang);
  const follow = useScreeningPrefs((s) => s.transcriptFollow);
  const setPrefs = useScreeningPrefs((s) => s.set);
  const transcript = useTranscript(movieId);
  const items = transcript.data?.items;
  const [q, setQ] = useState('');
  const shown = useMemo(() => (items ? searchTranscript(items, q) : []), [items, q]);
  const index = useMemo(() => buildIntervalIndex(shown), [shown]);
  const i = usePlaybackDerived((t) => itemAt(index, t), 10, [index]);
  const listRef = useRef<HTMLOListElement>(null);
  const onSeek = useCallback((t: number) => player.seek(t), [player]);

  useEffect(() => {
    // scroll only the list (scrollIntoView would also scroll the rail and the page)
    if (!follow) return;
    const list = listRef.current;
    const el = list?.querySelector<HTMLElement>('[data-current]');
    if (list && el)
      list.scrollTop +=
        el.getBoundingClientRect().top - list.getBoundingClientRect().top - list.clientHeight / 3;
  }, [i, follow, lang, shown]);

  if (!items?.length) return <SubtitleFallback />;
  // the language toggle only makes sense when some lines were translated
  const hasEnglish = items.some((u) => u.text_en && u.language !== 'en');
  const original = transcript.data?.film_language
    ? languageName(transcript.data.film_language)
    : 'Original';

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1">
        <div className="relative min-w-0 flex-1">
          <Search
            aria-hidden
            className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-ink-subtle"
          />
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape' && q) {
                e.stopPropagation();
                setQ('');
              }
              if (e.key === 'Enter' && shown[0]) onSeek(shown[0].start_s);
            }}
            placeholder="Search lines"
            aria-label="Search the transcript"
            className={cn(inputBase, 'h-8 pl-7 pr-7 text-xs [&::-webkit-search-cancel-button]:hidden')}
          />
          {q && (
            <button
              type="button"
              aria-label="Clear the search"
              onClick={() => setQ('')}
              className="absolute right-1.5 top-1/2 grid size-5 -translate-y-1/2 place-items-center rounded text-ink-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
            >
              <X aria-hidden className="size-3.5" />
            </button>
          )}
        </div>
        {hasEnglish && (
        <div
          role="radiogroup"
          aria-label="Transcript language"
          className="flex rounded-lg bg-surface-2 p-0.5"
          onKeyDown={(e) => {
            // WAI-ARIA radio group: arrows move the selection (and focus)
            if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
            e.preventDefault();
            if (!hasEnglish) return;
            const next = lang === 'en' ? 'original' : 'en';
            setPrefs({ transcriptLang: next });
            e.currentTarget.querySelector<HTMLElement>(`[data-lang="${next}"]`)?.focus();
          }}
        >
          {(['original', 'en'] as const).map((l) => (
            <button
              key={l}
              type="button"
              role="radio"
              data-lang={l}
              aria-checked={lang === l}
              tabIndex={lang === l ? 0 : -1}
              disabled={l === 'en' && !hasEnglish}
              onClick={() => setPrefs({ transcriptLang: l })}
              className={cn(
                'rounded-md px-2 py-1 text-2xs font-medium transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-40',
                lang === l ? 'bg-surface-3 text-ink' : 'text-ink-muted hover:text-ink',
              )}
            >
              {l === 'en' ? 'English' : original}
            </button>
          ))}
        </div>
        )}
        <IconButton
          label={follow ? 'Stop following playback' : 'Follow playback'}
          size="sm"
          aria-pressed={follow}
          onClick={() => setPrefs({ transcriptFollow: !follow })}
          className={follow ? 'text-accent-fg' : undefined}
        >
          <Locate aria-hidden />
        </IconButton>
      </div>
      {q && (
        <p className="text-2xs text-ink-subtle" role="status">
          {shown.length} of {items.length} lines match
        </p>
      )}
      <ol
        ref={listRef}
        aria-label="Transcript"
        className="max-h-72 space-y-0.5 overflow-y-auto pr-1"
        onWheel={() => follow && setPrefs({ transcriptFollow: false })}
        onTouchMove={() => follow && setPrefs({ transcriptFollow: false })}
      >
        {shown.map((u, k) => (
          <TranscriptLine
            key={u.id}
            u={u}
            lang={hasEnglish ? lang : 'original'}
            current={k === i}
            color={speakerColor(u.speaker, theme)}
            q={q}
            fps={fps}
            onSeek={onSeek}
          />
        ))}
      </ol>
      {transcript.data && <p className="text-2xs text-ink-subtle">{summary(transcript.data, hasEnglish)}</p>}
    </div>
  ); // prettier-ignore
}

/** Before P07 has run: the embedded subtitle track, if any. */
function SubtitleFallback() {
  const { movieId } = useScreening();
  const player = usePlayer();
  const track = useScreeningPrefs((s) => s.subtitleTrack);
  const data = useSegments(movieId, 'subtitle', { subtitleTrack: track }).data;
  const subs = useMemo(() => data?.items ?? [], [data]);
  const index = useMemo(() => buildIntervalIndex(subs), [subs]);
  const i = usePlaybackDerived((t) => itemAt(index, t), 10, [index]);
  if (!subs.length)
    return (
      <PanelEmpty icon={MessageSquareText} prompt="P07 (speech) and P10 (named speakers)">
        A live, speaker-named transcript with karaoke word highlighting.
      </PanelEmpty>
    );
  const anchor = Math.max(0, i);
  const from = Math.max(0, anchor - 3);
  return (
    <div className="space-y-2">
      <p className="text-2xs text-ink-subtle">From embedded subtitles until speech recognition runs.</p>
      <ol className="max-h-56 space-y-1 overflow-y-auto pr-1" aria-label="Transcript">
        {subs.slice(from, anchor + 8).map((s, k) => (
          <li key={s.id}>
            <button
              type="button"
              onClick={() => player.seek(s.start_s)}
              aria-current={from + k === i || undefined}
              className={cn(
                'w-full rounded-md px-2 py-1 text-left text-xs',
                from + k === i ? 'bg-accent/15 text-ink' : 'text-ink-muted hover:bg-surface-2',
              )}
            >
              <span className="tabular mr-2 font-mono text-2xs text-ink-subtle">
                {formatFrameTimecode(s.start_s)}
              </span>
              <span className="whitespace-pre-line">{s.label}</span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  ); // prettier-ignore
}
