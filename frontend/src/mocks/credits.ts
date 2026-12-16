/** Mock cast & crew (fictional people, like the mock library). */
import type { Credit, CreditsResponse, CreditStatus } from '@/lib/api/credits';

const ROLES: CreditsResponse['roles'] = [
  { id: 'actor', label: 'Actor', group: 'cast' },
  { id: 'director', label: 'Director', group: 'direction' },
  { id: 'writer', label: 'Writer', group: 'direction' },
  { id: 'music_director', label: 'Music director', group: 'music' },
  { id: 'lyricist', label: 'Lyricist', group: 'music' },
  { id: 'cinematographer', label: 'Cinematographer (DOP)', group: 'camera' },
  { id: 'editor', label: 'Editor', group: 'camera' },
  { id: 'producer', label: 'Producer', group: 'production' },
  { id: 'production_house', label: 'Production house', group: 'production' },
];
const GROUPS = [
  ['cast', 'Cast'],
  ['direction', 'Direction & writing'],
  ['music', 'Music'],
  ['camera', 'Camera & editing'],
  ['design', 'Art, costume & VFX'],
  ['action', 'Action & dance'],
  ['sound', 'Sound'],
  ['production', 'Production & distribution'],
] as const;

let nextId = 1;
function credit(
  role: string,
  name: string,
  sources: Credit['sources'],
  extra: Partial<Credit> = {},
): Credit {
  const id = nextId++;
  const ocr = sources.includes('ocr');
  const status: CreditStatus = extra.status ?? 'auto';
  return {
    id,
    role,
    department: null,
    name,
    raw_name: name.toUpperCase(),
    character: null,
    billing_order: null,
    source: sources.filter((s) => s !== 'tmdb_person').join('+'),
    sources,
    status,
    confidence: ocr && sources.includes('tmdb') ? 0.95 : ocr ? 0.55 : 0.7,
    rationale: ocr
      ? `Read on a credit card at 2:${String(10 + id).padStart(2, '0')} ('${name.toUpperCase()}')`
      : 'Listed by TMDB; not read on a credit card',
    match_score: ocr && sources.includes('tmdb') ? 100 : null,
    conflict: null,
    song: null,
    ocr: ocr
      ? {
          evidence: [
            {
              card: id,
              t: 130 + id,
              text: name.toUpperCase(),
              label: null,
              parser: 'rules',
              conf: 1,
              frame: null,
              frame_url: null,
            },
          ],
          raw: [name.toUpperCase()],
          variants: [],
          parsers: ['rules'],
          span: ['opening_credits'],
          first_t: 130 + id,
        }
      : null,
    tmdb: sources.includes('tmdb') ? [{ job: role, character: null, order: null }] : null,
    person: { id, tmdb_id: sources.includes('tmdb') ? 9000 + id : null, name,
              original_name: null, known_for: null, popularity: null, photo_url: null,
              aliases: [] }, // prettier-ignore
    track_record: null,
    ...extra,
  };
}

export function mockCredits(movieId: number, title: string): CreditsResponse {
  nextId = movieId * 100 + 1;
  const conflict = { role: 'cinematographer', ocr: ['Ilango Ravi'], tmdb: ['Ilango Raveendran'],
                     note: 'the credit cards and TMDB name different people' }; // prettier-ignore
  const credits: Credit[] = [
    credit('actor', 'Arjun Velan', ['ocr', 'tmdb'], {
      billing_order: 0,
      character: 'Kathir',
      track_record: {
        acting: {
          career: { films: 24, lead_films: 15, mean_rating: 6.4 },
          prior: { films: 21, lead_films: 13, mean_rating: 6.3 },
        },
      },
    }),
    credit('actor', 'Meera Lakshmi', ['ocr', 'tmdb'], { billing_order: 1, character: 'Nila' }),
    credit('actor', 'Sathya Murthy', ['tmdb'], { billing_order: 2, character: 'Periyavar' }),
    credit('actor', 'Kavin Raj', ['ocr'], { billing_order: 1003, status: 'unverified',
      confidence: 0.39 }), // prettier-ignore
    credit('director', 'Selvi Anand', ['ocr', 'tmdb']),
    credit('writer', 'Selvi Anand', ['ocr', 'tmdb']),
    credit('music_director', 'Raghu Sekar', ['ocr', 'tmdb']),
    credit('lyricist', 'Thamarai Selvan', ['ocr']),
    credit('cinematographer', 'Ilango Ravi', ['ocr'], { status: 'conflict', conflict }),
    credit('cinematographer', 'Ilango Raveendran', ['tmdb'], { status: 'conflict', conflict }),
    credit('editor', 'Prakash Mohan', ['ocr', 'tmdb']),
    credit('production_house', 'Kaveri Talkies', ['ocr', 'tmdb'], { person: null }),
  ];
  const byGroup = new Map<string, Credit[]>();
  for (const c of credits) {
    const g = ROLES.find((r) => r.id === c.role)?.group ?? 'production';
    byGroup.set(g, [...(byGroup.get(g) ?? []), c]);
  }
  const counts: CreditsResponse['counts'] = { total: credits.length };
  for (const c of credits) counts[c.status] = (counts[c.status] ?? 0) + 1;
  return {
    movie: {
      id: movieId, title, tmdb_id: 4242, poster_url: null, backdrop_url: null,
      release_date: '2024-05-17', original_title: null, original_language: 'ta',
      genres: ['Drama', 'Thriller'], keywords: ['village', 'family feud'], overview: null,
      match: { status: 'ok', method: 'search', score: 0.86 },
    }, // prettier-ignore
    roles: ROLES,
    groups: GROUPS.map(([id, label]) => ({ id, label, credits: byGroup.get(id) ?? [] })),
    counts,
  };
}
