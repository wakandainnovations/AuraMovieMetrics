# Features and data sources

What AuraMovieMetrics reads from its sibling projects, how each source maps onto our targets, and
the derived social features. Everything here is **read-only** on the other projects' tables.

## Social sources (P18)

AuraSocialMediaService writes to the shared `aura` database, schema `public`. We read it through
`backend/amm/services/social_source.py`, inside a `SET TRANSACTION READ ONLY` transaction. Every
table and column name comes from `backend/amm/taxonomy/social.yaml` (`source:`), is checked as an
identifier, and is always schema-qualified. A missing table is skipped and listed in
`stats.missing_tables`. Its migrations are in `../AuraSocialMediaService/db/migration`
(`V1`–`V48`).

### Matching a film

| Table | Columns read | Use |
|---|---|---|
| `tracked_releases` | `id, tmdb_id, entity_name, title, original_title, release_date, language, keywords, context_terms, excluded` | The release a film is tracked as. Match rules, in order: same TMDB id (confidence 1.0); else a folded-title fuzzy ratio ≥ `match.title_min` 82 against `title`, `original_title` and each tracked keyword (`"SathyavanSavithiri"`), ± `year_bonus` / `year_penalty` by release year. `context_terms` (cast, director, composer) are stored with the match; they are not mapped to characters, which get names from credits / TMDB. |
| `managed_entities` (`type = 'MOVIE'`) | `id, name, release_date, language` | The entity id the analyser and summaries are keyed by. It is joined on `lower(name) = lower(entity_name)`. An entity with no release is still a candidate. |
| `entity_keywords` | (listed in the taxonomy; the release row's `keywords` is used) | — |

A candidate at or above `match.auto_accept` 0.8 is linked automatically. Otherwise the candidates
are stored in `movies.social.candidates` and the Validation page lets you pick one (`PUT
/social/match`). A manual choice, including "no match", survives re-runs.

Example: *Satyavan Savitri* (file title "Satyavan_Savitri_Movie") matches `tracked_releases` 95
"Sathyavan Savithiri" (tmdb 1540824, released 2026-11-20) and `managed_entities` 9000033 by
folded title at confidence 1.0. "Sathyavan Savithiri", "Satyavan Savitri" and சத்தியவான்
சாவித்திரி all fold to `satyavan savtr`.
Voiced stops fold to their unvoiced pair (d→t, g→k, b→p), because Tamil script does not mark
voicing: the video title "Koodinge" and the lyric கூடிங்கே "kūṭiṅkē" both fold to `kutnk`.

### Posts

| Source table (`*_all` = live ∪ history) | Keyed by | Columns read | Kind |
|---|---|---|---|
| `x_posts_all` | `entity` = release `entity_name` | `id, text, created_at, author, permalink, language, content_intent, author_type, is_promotional, is_retweet, likes_count, comment_count, shares_count, views_count` | post |
| `instagram_posts_all` | `entity` | `id, text, timestamp, …, like_count, comments_count, reshare_count, views` | post |
| `reddit_posts_all` | `entity` | `id, title + text, created_at, …, score, num_comments` | post |
| `youtube_comments_all` | `entity` | `id, text, published_at, …, video_id, video_title, likes_count, reply_count` | comment |
| `youtube_videos` | `entity` | `id, video_id, title, channel_title, published_at, permalink, view_count, like_count, comment_count` | video (buzz only) |

Rows are kept from `window_days_before` 60 days before release to `window_days_after` 90 after,
newest first, capped at `max_posts`. Authors typed `irrelevant` are dropped.

**History rows have no text.** `*_history` keeps ids, dates, engagement and flags, but `text` is
NULL. For *Sathyavan Savithiri* all 2,154 rows (1,625 X, 111 Instagram, 418 YouTube comments, 0
Reddit) are history rows. Such posts still count, through their analyser label and aspect, their
video and the aspect summaries, but the text matchers (lyrics, dialogue, names, scene
descriptions, timestamps) only work on live rows.

### Sentiment, aspects and relevance

| Table | Columns read | Use |
|---|---|---|
| `mentions_all` ↔ `mention_entities_all` | `id, platform, post_id, content, author, post_date, sentiment, sentiment_score, permalink, review_aspect_category`; `mention_id, managed_entity_id` | **AuraSentimentAnalyser's output**, the polarity we use. `sentiment` is POSITIVE / NEUTRAL / NEGATIVE and `sentiment_score` is 0–100 positivity (in practice NEG ≤ 50, NEU 51–72, POS ≥ 76). A mention is joined to its platform row by `(platform, post_id)`. Mentions without a platform row become posts of their own. |
| `claude_mention_scores` | `mention_id, claude_irrelevant, claude_is_promotional, claude_final_score` (by `entity_id`) | A second relevance pass. Irrelevant posts are weighted ×0, promotional ones ×0.3. |
| `film_audience_feedback` | `id, polarity (liked/disliked), aspect, subject, detail, post_count, people_count, share_pct, sample_mention_ids` | **The per-film summary of the posts.** Each row is one weighted "feedback post" of weight `post_count − samples already counted` that links by aspect (table below). Its sample mentions inherit its targets (method `feedback_sample`). |

The raw platform tables also carry `sentiment_category` / `sentiment_score`. Those are a topic
label (`media.movie`) and a score that does not bucket into polarity (as AuraService notes), so we
don't use them. Without an analyser label, a post with text falls back to the lexicon in
`social.yaml` (`sentiment:`: English, Tanglish, Tamil, Telugu and Hindi, with negators and
intensifiers). The AuraSentimentAnalyser repo is not on this machine; its labels in `mentions`
are what we reuse.

### Post weight

`weight = intent × promo × repost × relevance`:
- intent: organic opinion 1.0, news 0.4, trade or box-office update 0.3, fan-amplified promo 0.3,
  official promo 0, unknown 0.7
- promo: ×0.3
- repost: ×0.2
- Claude "irrelevant": ×0

`eng_weight = min(8, 1 + log1p(likes + 2·comments + 3·shares + 0.001·views))`.

## Links: post → target

`services/social_link.py` (pure). Every link has a target (`movie:film`, `segment:<key>`,
`aspect:<key>`, `song:<id>`, `scene:<id>`, `character:<id>`, `utterance:<id>`), a method, a
confidence (0–1) and its evidence. Links below `link.min_confidence` 0.45 are dropped. Each
post+target keeps its most confident link; the other methods and their evidence are kept under
`evidence.also`. A post links to at most 4 non-movie targets.

| Method | Target | Rule (taxonomy `link:`) |
|---|---|---|
| `entity` | movie | Every kept post (1.0) |
| `aspect` | segment / aspect | Analyser `review_aspect_category` → `aspect_categories` (`SECOND_HALF` → second half, `MUSIC_SONGS` → songs, `ACTING_CAST_PERFORMANCE` → performance, …) |
| `segment_words` | segment | First half / second half / interval / climax / BGM words in a clause; the clause's own sentiment ("first half good **but** second half drags") |
| `song_video` / `song_video_comment` | song | A YouTube video whose title names the song (or whose title phrase is in its lyrics) and its comments |
| `yt_timestamp` | song (+ lyric line) | "2:35" in a comment on a song video, giving the lyric line at that point |
| `song_title` / `lyric_quote` | song | Folded fuzzy match of the song's title, or of a lyric line ≥ 3 words (romanised, original or English) |
| `dialogue_quote` | utterance + scene | A quotable line (impact ≥ 0.4, ≥ 2 words and ≥ 8 folded letters) |
| `name` | character | Character name, actor or aliases (credits, TMDB person), after removing the film's own title ("Sathyavan Savithiri" names the film, not Savithri) |
| `description` | scene | Embedding similarity of the post to scene documents (summary, types, location, visual cues such as "black and white" from P12 saturation ≤ 0.07, a few lines). MiniLM if cached, else char TF-IDF. Needs cos ≥ 0.38 / 0.22 and to stand out (z ≥ 1.8 or a 0.12 margin). End-credit scenes and scenes under 1 s are not candidates (`exclude_regions`, `min_scene_s`) |
| `feedback` / `feedback_sample` | per aspect | Summary rows by `aspect` (table below) and their sample mentions |
| `llm` | song / scene / character | Ambiguous posts (two close candidates, or the best in the 0.45–0.72 band) are batched to the LLM (`prompts/social_link.md`, Haiku `effort: low`, or Ollama). Answers are cached on disk, capped at 240 posts and $1 per run within the movie budget, and accepted at ≥ 0.6 |

`film_audience_feedback.aspect` → target: first_half / second_half / interval_scene / climax →
segment; music → songs; background_score → BGM; lead / supporting / villain performance and comedy
→ the character named in `subject`; scene / introduction_scene → the scene matched by description;
song → the song named in `subject` (else the Songs segment); dialogues / story / screenplay /
direction / pacing / visuals / emotion / action / message → aspect; overall / other → the film.

Snapshots go to `movie_metrics.social_posts` (only linked posts, text ≤ 2,000 characters) and
`social_links` (unique per movie, source post and target), plus `social/links.json`.

## Reception per target

`services/social_reception.py`. Each linked post counts once per target with weight `w =
confidence × weight`.

- **volume**: posts, weighted volume Σ w·eng_weight, `labelled_n` (posts with a sentiment),
  `buzz` (share of the type's weighted volume, %).
- **approval** (0–100): weighted mean of (polarity + 1)/2. `approval_raw` is the plain value.
  `approval` is shrunk towards the film's own approval with `shrink_k` 5 pseudo-posts.
  `approval_engaged` weights by engagement too.
- **readme_score**: the AuraSocialMediaService README formula, `% positive × mean positive score /
  100`, computed on the weighted counts. *Sathyavan Savithiri*: 58.9 over 2,183 posts (unweighted
  label counts give 57.4% × 88 / 100 ≈ 50.5).
- **net** (−100..100), the emotion mix (keyword families in `emotions.yaml`), engagement totals,
  platforms, methods.
- **time profile**: a daily series from day −30 to +30, phase shares (pre-release, opening
  weekend, first week, later) and the peak day.

## Predicted vs observed

`services/social_compare.py`, configured in `social.yaml` `compare.levels`:

| Level | Predicted (our model) | Observed |
|---|---|---|
| scene | `scores.emotion` (approval), `scores.memorability` (buzz) | approval, buzz |
| song | song `overall` (approval), `virality` (buzz) | approval, buzz |
| character | P17 emotional-range intensity (approval), screen share (buzz) | approval, buzz |
| segment | first/second-half engagement, interval hook, climax payoff, songs, craft parts | approval |
| movie | the 0–10 rating × 10 | approval, README score (across films) |

A target is compared when it has ≥ 3 posts with a sentiment (approval) or is predicted at all
(buzz, 0 when unlinked). A level needs ≥ 3 targets. The stats are:
- Spearman ρ (with p and a bootstrap 90% CI), Kendall τ, Pearson r
- calibration bins and MAE (approval)
- misses: rank gaps ≥ 25 percentile points, with sample posts

Results go to `validation_results` (one row per target and metric, `model_version`) and
`social/validation.json`.

## Tuner

`services/tuning.py`, `services/tuning_run.py`; `amm validate tune`, `POST /api/validation/tune`.

- **Kinds**:
  - `scene_emotion`: `audience.yaml` `scores.emotion`, a weighted mean of induced intensity,
    engagement p90 and reaction peak
  - `audience_stimulus`: `profiles.yaml` `audience_model.stimulus`, a power mean (p = 2) over each
    scene's mean `f_*` features from `audience/steps.parquet`
- **Targets per scene**, as within-film percentiles: observed approval and buzz from
  `validation_results`, and human ratings (Screening Room `scene_emotion` ratings, `scene_score`
  corrections of `emotion`, weighted ×2).
- **Fit**: Nelder–Mead on log-weight multipliers, maximising the correlation with each target's
  ranks, with an L2 pull to the baseline (0.6) and each weight held within ×/÷4 of baseline. The
  total weight is kept.
- **Report**: before vs leave-one-out after (10 folds when there are more than 10 scenes). A
  proposal "improves" at a gain ≥ 0.02 ρ. It needs ≥ 6 samples (`insufficient` otherwise; those
  cannot be activated).
- **Versions** (`model_versions`): proposed → active → retired. Activating writes
  `$AMM_DATA_DIR/tuning/active.json`, which `scene_scores` and `audience_model` read. Its hash is
  in their fingerprints, so activating or rolling back re-runs exactly those stages (and
  downstream) on the next analysis. The YAML is never edited.
