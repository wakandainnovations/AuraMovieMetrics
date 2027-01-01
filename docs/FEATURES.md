# Features and data sources

Three parts: what the software measures in a film, what it reads from its sibling projects (always
**read-only**) and how that maps onto a film, and every feature exported to AuraPredictor.

## What is measured (v1.0)

Every score keeps its inputs and a short reason, shown in the app. The stage names are those of the
Analysis page and `backend/amm/stages`.

| Area | Measured | Stages | Where to see it |
|---|---|---|---|
| Structure | Shots, scenes, acts, interval, opening and end credits, sagging stretches | `shots`, `scenes`, `credit_regions`, `refine_scenes` | Screening Room, Scenes |
| Sound | Dialogue, music and effects apart; speech, singing, silence; applause, gunfire and other events; loudness | `audio_separation`, `audio_segmentation`, `audio_events`, `audio_features` | Screening Room |
| Score | Background-music cues, recurring themes, drops, mood | `bgm_cues` | Screening Room |
| Words | Transcript with word times, language per line, English translation, who speaks, by name | `asr`, `diarization`, `translate`, `transcript_qc`, `active_speaker`, `speaker_identity` | Screening Room transcript |
| People | Faces, screen time, characters and lead order, entrances, cast matched to credits | `faces`, `face_tracks`, `face_clusters`, `identity`, `characters`, `roles` | Cast & Crew |
| Credits | Names read from the cards, matched to TMDB | `credits_ocr`, `credits_parse`, `tmdb_enrich` | Cast & Crew |
| Emotion shown | From faces, voices and words, joined per person and moment | `facial_emotion`, `speech_emotion`, `text_emotion`, `emotion_fusion` | Screening Room |
| Picture | Setting, crowd, weather, time of day; camera movement, slow motion, colour, framing; dance and fight energy | `visual_tags`, `cinematography`, `pose_energy` | Screening Room, Scenes |
| Story | What happens in each scene, its type, stakes, comedy, twists; logline and synopsis; film archetypes | `scene_understanding`, `movie_synthesis`, `film_archetypes` | Report, Scenes |
| Audience | Emotion felt, engagement and tension over time, peaks, drop-off risk | `audience_model` | Screening Room, Report |
| Scores | Per scene (emotion, rubric, craft, memorability), per song (audio, lyrics, video, placement), and the film's rating with its parts and penalties | `scene_scores`, `songs_detect`, `song_*`, `movie_scorecard` | Report, Scenes, Songs |
| Outlook | Expected rating for an audience, what works, what is missing, what to fix and what that is worth | on request, from the scorecard and a persona | Outlook, Personas |
| Clips | One take, song or cue against reference scenes; two takes compared | the clip graph (`stages/clips.py`) | Director Studio |
| Check | Reception of released films against the scores; the rating's miss against Whistle | `social_link`, `social_validation` | Validation, Outlook |
| Export | The features below | `predictor_export` | Features |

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

## Predictor features (P19)

<!-- predictor-features:begin (generated by `amm features doc`; edit predictor.yaml) -->

Schema version **1.3.0** (`backend/amm/taxonomy/predictor.yaml`). Every feature may be null (not measured on this film). *Pre* = known before release (from the film, its credits, track records before the release date, TMDB metadata); *post* = only after release, never sent as a pre-release input. **AuraPredictor** names the equivalent column in `movie_prediction_features` or `factor_definitions` when one exists.

### Movie level (151 features)

#### Content

Story shape, structure, scene mix and the audience emotions the film induces.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `runtime_min` | Film runtime from the media file. | number | min | 0 – 400 | `ingest` | pre | `runtime` |
| `story_min` | Runtime between the opening and end credits. | number | min | 0 – 400 | `movie_scorecard` | pre | — |
| `language` | Primary spoken language (ISO 639-1; sent as AuraPredictor's language name), from the transcript's language mix, else the analysis language. | string | — | — | `ingest` | pre | `primary_language` |
| `genres` | TMDB genres, in TMDB order (sent comma-separated as genre). | string_list | — | — | `tmdb_enrich` | pre | `genre` |
| `primary_genre` | The LLM synthesis' primary genre, from watching the film. | string | — | — | `movie_synthesis` | pre | — |
| `scene_count` | Number of scenes. | integer | scenes | 0 – 2000 | `scenes` | pre | — |
| `mean_scene_s` | Mean scene length. | number | s | 0 – 3600 | `scenes` | pre | — |
| `engagement_mean` | Mean virtual-audience engagement over the story. | number | score 0-100 | 0 – 100 | `audience_model` | pre | — |
| `engagement_p90` | 90th percentile of engagement over the story. | number | score 0-100 | 0 – 100 | `audience_model` | pre | — |
| `first_act_grip` | Mean engagement over the first 20 minutes of story. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `sagging_middle_min` | Longest stretch between Act I and Act III under the film median - 5. | number | min | 0 – 400 | `movie_scorecard` | pre | — |
| `second_half_drop` | Mean engagement before the interval minus after it (positive = the second half is weaker). | number | points | -100 – 100 | `movie_scorecard` | pre | — |
| `interval_hook` | Strength of the run-up to the interval: lift over the median, rubric and reactions. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `climax_payoff` | Climax lift, peak, rubric and reactions. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `emotional_variety` | Entropy of the audience emotion mix and how often the dominant emotion changes. | number | index 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `arc_shape` | Best-fitting of the six Reagan et al. arc shapes on the audience fortune curve (null when no fit is clear). | category | — | rags_to_riches, tragedy, man_in_a_hole, icarus, cinderella, oedipus | `movie_scorecard` | pre | — |
| `arc_fit` | Correlation of the fortune curve with the chosen arc shape. | number | Pearson r | -1 – 1 | `movie_scorecard` | pre | — |
| `arc_fit_rags_to_riches` | Correlation with a steady rise. | number | Pearson r | -1 – 1 | `movie_scorecard` | pre | — |
| `arc_fit_tragedy` | Correlation with a steady fall. | number | Pearson r | -1 – 1 | `movie_scorecard` | pre | — |
| `arc_fit_man_in_a_hole` | Correlation with fall then rise. | number | Pearson r | -1 – 1 | `movie_scorecard` | pre | — |
| `arc_fit_icarus` | Correlation with rise then fall. | number | Pearson r | -1 – 1 | `movie_scorecard` | pre | — |
| `arc_fit_cinderella` | Correlation with rise, fall, rise. | number | Pearson r | -1 – 1 | `movie_scorecard` | pre | — |
| `arc_fit_oedipus` | Correlation with fall, rise, fall. | number | Pearson r | -1 – 1 | `movie_scorecard` | pre | — |
| `fortune_0` | Audience fortune (induced valence, z-scored over the film), mean of the 1st eighth of the story. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `fortune_1` | Fortune, 2nd eighth. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `fortune_2` | Fortune, 3rd eighth. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `fortune_3` | Fortune, 4th eighth. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `fortune_4` | Fortune, 5th eighth. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `fortune_5` | Fortune, 6th eighth. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `fortune_6` | Fortune, 7th eighth. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `fortune_7` | Fortune, last eighth. | number | z | -6 – 6 | `movie_scorecard` | pre | — |
| `peak_count` | Prominent engagement peaks on the arc. | integer | peaks | 0 – 200 | `movie_scorecard` | pre | — |
| `whistle_moments` | Predicted whistle / applause moments at p >= 0.5. | integer | moments | 0 – 500 | `audience_model` | pre | — |
| `elevation_moments` | Hero intro / elevation scenes (confidence >= 0.4). | integer | scenes | 0 – 500 | `scene_understanding` | pre | — |
| `fights_per_hour` | Fight / chase scenes per hour of story. | number | per hour | 0 – 60 | `scene_understanding` | pre | — |
| `comedy_share` | Share of story time in comedy-track scenes. | number | fraction | 0 – 1 | `scene_understanding` | pre | — |
| `dialogue_density_wpm` | Dialogue words per minute of story. | number | words/min | 0 – 400 | `translate` | pre | — |
| `lead_screen_share` | The hero's screen time as a share of the story. | number | % | 0 – 100 | `characters` | pre | — |
| `hero_villain_balance` | Villain screen time / hero screen time. | number | ratio | 0 – 50 | `characters` | pre | — |
| `certification_risk` | Highest certification dimension (violence, language, sensuality, disturbing). A risk signal, not a rating. | number | risk 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `certification_band` | Indicative CBFC band from certification_risk. Sent as AuraPredictor's cbfcRating (U, UA or A) unless the user enters the real certificate. | category | — | U, UA 7+, UA 13+, UA 16+, A | `movie_scorecard` | pre | `cbfc_rating` |
| `top_audience_emotion` | The audience emotion family with the largest share of story time. | category | — | joy, love, sadness, fear, anger, surprise, disgust, heroism, tension, calm, devotion, boredom | `audience_model` | pre | — |
| `audience_share_joy` | Share of story time the audience feels joy. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_love` | Share of story time, love. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_sadness` | Share of story time, sadness. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_fear` | Share of story time, fear. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_anger` | Share of story time, anger. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_surprise` | Share of story time, surprise. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_disgust` | Share of story time, disgust. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_heroism` | Share of story time, heroism / elevation. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_tension` | Share of story time, tension. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_calm` | Share of story time, calm. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_devotion` | Share of story time, devotion / spiritual. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `audience_share_boredom` | Share of story time, boredom. | number | fraction | 0 – 1 | `audience_model` | pre | — |

#### Music

Songs and background score.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `song_count` | Songs in the film. | integer | songs | 0 – 40 | `songs_detect` | pre | — |
| `songs_per_hour` | Songs per hour of story. | number | per hour | 0 – 20 | `songs_detect` | pre | — |
| `song_minutes` | Total song time. | number | min | 0 – 200 | `songs_detect` | pre | — |
| `song_share` | Song time as a share of the story. | number | fraction | 0 – 1 | `songs_detect` | pre | — |
| `song_mean_overall` | Mean overall song score. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `song_max_overall` | Best song's overall score. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `song_mean_virality` | Mean predicted song virality. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `song_max_virality` | Most viral song's predicted virality. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `speed_breakers` | Songs placed where the audience is likely to drop (speed breakers). | integer | songs | 0 – 40 | `song_scores` | pre | — |
| `song_mean_tempo_bpm` | Mean song tempo. | number | bpm | 0 – 300 | `song_audio` | pre | — |
| `song_mean_energy` | Mean song energy. | number | 0-1 | 0 – 1 | `song_audio` | pre | — |
| `bgm_cue_count` | Background-score cues. | integer | cues | 0 – 2000 | `bgm_cues` | pre | — |
| `bgm_theme_count` | Distinct recurring BGM themes. | integer | themes | 0 – 500 | `bgm_cues` | pre | — |

#### Star & crew

Lead, supporting cast, director and music director, with track records before this film's release.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `lead_actor_name` | The actor playing the lead-ranked character (else the first-billed actor), as credited here. | string | — | — | `characters` | pre | `lead_actor_1` |
| `lead_actor_aura_name` | The lead's name as AuraPredictor's data spells it (matched by TMDB id, then exact name, then letters only). Null: not in its data, so it treats the lead as unknown. | string | — | — | `tmdb_enrich` | pre | `leadActor` |
| `lead_actor_prior_films_count` | The lead's films before the release date that are in india_movies_data_collection (actors_data_collection joined by title and year; AuraPredictor's definition). 0 = not in its filmography. | integer | films | 0 – 1000 | `tmdb_enrich` | pre | `lead_actor_prior_films_count` |
| `lead_actor_hits_last3` | Hits and blockbusters (revenue / budget above 2) among the lead's last 3 prior films. | integer | films | 0 – 3 | `tmdb_enrich` | pre | `lead_actor_hits_last3` |
| `lead_actor_flops_last3` | Flops (revenue / budget 2 or less) among the lead's last 3 prior films; a film without a budget is neither. | integer | films | 0 – 3 | `tmdb_enrich` | pre | `lead_actor_flops_last3` |
| `lead_actor_hit_flop_ratio_last3` | hits_last3 / flops_last3; hits_last3 when there is no flop; null when there is neither (AuraPredictor history.py). | number | ratio | 0 – 3 | `tmdb_enrich` | pre | `lead_actor_hit_flop_ratio_last3` |
| `lead_actor_movie_count` | The lead's career films before the release date, from india_movies_data_collection's lead_actor_N_movie_count columns (counts films outside the table too). | integer | films | 0 – 2000 | `tmdb_enrich` | pre | `lead_actor_1_movie_count` |
| `lead_actor_prior_hit_rate` | Hits / judged prior films with the lead billed 1-3, by india_movies_data_collection's hit_flop_avg verdict (our measure, not AuraPredictor's tiers). | number | fraction | 0 – 1 | `tmdb_enrich` | pre | — |
| `lead_actor_career_films` | All prior acting credits in actors_data_collection (any language, any billing). | integer | films | 0 – 2000 | `tmdb_enrich` | pre | — |
| `lead_actor_prior_mean_rating` | Mean rating of the lead's prior films. | number | rating 0-10 | 0 – 10 | `tmdb_enrich` | pre | — |
| `lead_actor_tmdb_popularity` | The lead's TMDB popularity when the credits were fetched. | number | TMDB popularity | 0 – 10000 | `tmdb_enrich` | pre | — |
| `supporting_actors` | The next billed actors after the lead (up to 4: AuraPredictor's billing slots 2-5, lead_actor_2-5), as credited here. | string_list | — | — | `tmdb_enrich` | pre | `lead_actor_2` |
| `supporting_actors_aura` | supporting_actors in AuraPredictor's spelling where its data has the actor, else as credited (what is sent as supportingActors). | string_list | — | — | `tmdb_enrich` | pre | `supportingActors` |
| `supporting_actor_count` | Number of supporting_actors. AuraPredictor notes that empty slots lower its prediction. | integer | actors | 0 – 4 | `tmdb_enrich` | pre | — |
| `supporting_actors_known` | Supporting actors AuraPredictor's data has (it treats the rest as unknown). | integer | actors | 0 – 4 | `tmdb_enrich` | pre | — |
| `ensemble_avg_prior_hit_rate` | Mean prior hit rate (hit_flop_avg verdicts) over the lead and supporting actors that have one. | number | fraction | 0 – 1 | `tmdb_enrich` | pre | — |
| `named_cast_screen_share` | Share of character screen time that belongs to identified (named) actors. | number | fraction | 0 – 1 | `characters` | pre | — |
| `director_name` | The credited director (a TMDB-linked credit first), as credited here. | string | — | — | `credits_parse` | pre | `director` |
| `director_aura_name` | The director's name as AuraPredictor's data spells it; null when it does not have them. | string | — | — | `tmdb_enrich` | pre | `director` |
| `director_prior_films_count` | Prior films in india_movies_data_collection whose first credited director is this person (AuraPredictor's definition). | integer | films | 0 – 1000 | `tmdb_enrich` | pre | `director_prior_films_count` |
| `director_hits_last3` | Hits and blockbusters (revenue / budget above 2) among the director's last 3 prior films. | integer | films | 0 – 3 | `tmdb_enrich` | pre | `director_hits_last3` |
| `director_flops_last3` | Flops among the director's last 3 prior films. | integer | films | 0 – 3 | `tmdb_enrich` | pre | `director_flops_last3` |
| `director_hit_flop_ratio_last3` | hits / flops over the last 3; hits when there is no flop; null when neither. | number | ratio | 0 – 3 | `tmdb_enrich` | pre | `director_hit_flop_ratio_last3` |
| `director_movie_count` | The director's career films before the release date (india_movies_data_collection director_movie_count). | integer | films | 0 – 1000 | `tmdb_enrich` | pre | `director_movie_count` |
| `director_prior_hit_rate` | Hits / judged prior films as director, by hit_flop_avg verdict (our measure). | number | fraction | 0 – 1 | `tmdb_enrich` | pre | — |
| `music_director_name` | The credited music director (a TMDB-linked credit first, then the most confident), as credited here. | string | — | — | `credits_parse` | pre | `music_director` |
| `music_director_aura_name` | The music director's name as AuraPredictor's data spells it; null when it does not have them. | string | — | — | `tmdb_enrich` | pre | `musicDirector` |
| `music_director_prior_films_count` | The music director's prior films in india_movies_data_collection, through their actors_data_collection credits (AuraPredictor's definition). 0 when they have no such credits. | integer | films | 0 – 1000 | `tmdb_enrich` | pre | `music_director_prior_films_count` |
| `music_director_hits_last3` | Hits and blockbusters among the music director's last 3 prior films. | integer | films | 0 – 3 | `tmdb_enrich` | pre | `music_director_hits_last3` |
| `music_director_flops_last3` | Flops among the music director's last 3 prior films. | integer | films | 0 – 3 | `tmdb_enrich` | pre | `music_director_flops_last3` |
| `music_director_hit_flop_ratio_last3` | hits / flops over the last 3; hits when there is no flop; null when neither. | number | ratio | 0 – 3 | `tmdb_enrich` | pre | `music_director_hit_flop_ratio_last3` |
| `music_director_movie_count` | The music director's career films before the release date (india_movies_data_collection music_director_movie_count). | integer | films | 0 – 1000 | `tmdb_enrich` | pre | `music_director_movie_count` |
| `production_companies` | TMDB production companies (sent comma-separated as productionCompany). | string_list | — | — | `tmdb_enrich` | pre | `productionCompany` |
| `track_record_as_of` | The release date the cast and crew history is measured before (TMDB release date). | string | date | — | `tmdb_enrich` | pre | — |

#### Craft

Sound, pacing, performance, cinematography, BGM fit and dialogue.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `craft_overall` | Mean of the six craft averages. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `craft_sound` | Duration-weighted sound craft. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `craft_pacing` | Duration-weighted pacing craft. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `craft_performance` | Duration-weighted performance craft. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `craft_cinematography` | Duration-weighted cinematography craft. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `craft_bgm_fit` | Duration-weighted fit of the background score. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `craft_dialogue` | Duration-weighted dialogue craft. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `aesthetic_mean` | Duration-weighted mean keyframe aesthetic score. | number | LAION 1-10 | 0 – 10 | `cinematography` | pre | — |
| `cut_rate_per_min` | Duration-weighted mean cuts per minute. | number | cuts/min | 0 – 300 | `shots` | pre | — |
| `mean_shot_s` | Mean shot length (story time / shots). | number | s | 0 – 600 | `shots` | pre | — |

#### Audience model

Virtual-audience outputs: the 0-10 rating, its components and penalties, scene memorability and drop risk.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `va_rating` | The virtual-audience rating. | number | rating 0-10 | 0 – 10 | `movie_scorecard` | pre | — |
| `va_verdict` | The rating's verdict label (e.g. Mixed). | string | — | — | `movie_scorecard` | pre | — |
| `va_rating_base` | Weighted mean of the components before penalties. | number | rating 0-10 | 0 – 10 | `movie_scorecard` | pre | — |
| `va_component_engagement` | Rating component: engagement. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_first_act` | Rating component: first act. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_interval` | Rating component: interval. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_climax` | Rating component: climax. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_craft` | Rating component: craft. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_songs` | Rating component: songs. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_variety` | Rating component: emotional variety. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_repeat` | Rating component: memorable moments. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_story` | Rating component: story, judged on the whole film. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_direction` | Rating component: direction, judged on the whole film. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_supporting` | Rating component: supporting cast, judged on the whole film. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_component_emotion` | Rating component: emotion, judged on the whole film. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `action_score` | Action, judged on the whole film (not a rating component); null with under 3 minutes of fights and chases. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `comedy_score` | Comedy, judged on the whole film (not a rating component); null with under 3 minutes of comedy scenes. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `villain_score` | Villain or strongest opponent, judged on the whole film (not a rating component); null without an antagonist. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `visuals_score` | Photography, world and spectacle, judged from frames of the key scenes (not a rating component). | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `va_penalty_total` | Sum of the penalties (sagging middle, second-half drop, drag). | number | rating points | 0 – 10 | `movie_scorecard` | pre | — |
| `drag_scene_count` | Scenes flagged as dragging. | integer | scenes | 0 – 2000 | `scene_scores` | pre | — |
| `repeat_value` | Memorable scenes, quotable lines, songs, peaks and whistles combined. | number | score 0-100 | 0 – 100 | `movie_scorecard` | pre | — |
| `memorability_mean` | Duration-weighted mean scene memorability. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `memorable_scene_share` | Share of scenes with memorability >= 60. | number | fraction | 0 – 1 | `scene_scores` | pre | — |
| `novelty_mean` | Duration-weighted mean scene novelty. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `skippable_mean` | Duration-weighted mean skippability. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `drop_risk_share` | Share of story time at drop risk. | number | fraction | 0 – 1 | `audience_model` | pre | — |

#### Social (post-release)

Observed reception from AuraSocialMediaService and TMDB votes. Post-release only: never a pre-release input.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `social_matched` | The film is matched to an AuraSocialMediaService release. | boolean | — | — | `social_link` | post | — |
| `social_posts` | Posts linked to the film as a whole. | integer | posts | 0 – 1e+08 | `social_link` | post | — |
| `social_approval` | Observed film approval (weighted sentiment). | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `social_readme_score` | AuraSocialMediaService README score: % positive x mean positive score / 100. | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `social_approval_gap` | Observed approval minus the virtual audience's predicted approval. | number | points | -100 – 100 | `social_validation` | post | — |
| `social_approval_first_half` | Observed approval of the first half. | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `social_approval_second_half` | Observed approval of the second half. | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `social_approval_interval` | Observed approval of the interval block. | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `social_approval_climax` | Observed approval of the climax. | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `social_approval_bgm` | Observed approval of the background score. | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `social_song_max_buzz` | Highest observed buzz of any song. | number | score 0-100 | 0 – 100 | `social_validation` | post | — |
| `tmdb_vote_average` | TMDB vote average (votes come after release). | number | rating 0-10 | 0 – 10 | `tmdb_enrich` | post | — |
| `tmdb_vote_count` | TMDB vote count. | integer | votes | 0 – 1e+08 | `tmdb_enrich` | post | — |

### Scene level (24 features)

#### Content

Story shape, structure, scene mix and the audience emotions the film induces.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `idx` | 0-based scene index (shown +1 in the UI). | integer | — | 0 – 5000 | `scenes` | pre | — |
| `start_s` | Scene start. | number | s | 0 – 36000 | `scenes` | pre | — |
| `duration_s` | Scene length. | number | s | 0 – 36000 | `scenes` | pre | — |
| `position` | Scene midpoint as a share of the runtime. | number | fraction | 0 – 1 | `scenes` | pre | — |
| `region` | Credit region the scene lies in (null for story). | string | — | — | `credit_regions` | pre | — |
| `primary_type` | Most confident scene type (taxonomy/scene_types.yaml). | string | — | — | `scene_understanding` | pre | — |
| `is_song` | The scene overlaps a song. | boolean | — | — | `songs_detect` | pre | — |
| `character_count` | Characters on screen in the scene. | integer | characters | 0 – 500 | `characters` | pre | — |
| `expressed_family` | Dominant on-screen (expressed) emotion family. | string | — | — | `emotion_fusion` | pre | — |
| `expressed_intensity` | Expressed emotion intensity. | number | intensity 0-100 | 0 – 100 | `emotion_fusion` | pre | — |
| `audience_family` | Dominant induced (audience) emotion family. | string | — | — | `audience_model` | pre | — |
| `audience_intensity` | Induced emotion intensity. | number | intensity 0-100 | 0 – 100 | `audience_model` | pre | — |

#### Craft

Sound, pacing, performance, cinematography, BGM fit and dialogue.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `craft_overall` | Scene craft score. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `aesthetic` | Mean keyframe aesthetic score. | number | LAION 1-10 | 0 – 10 | `cinematography` | pre | — |
| `cut_rate_per_min` | Cuts per minute. | number | cuts/min | 0 – 300 | `shots` | pre | — |

#### Audience model

Virtual-audience outputs: the 0-10 rating, its components and penalties, scene memorability and drop risk.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `engagement_mean` | Mean engagement in the scene. | number | score 0-100 | 0 – 100 | `audience_model` | pre | — |
| `engagement_peak` | Peak engagement in the scene. | number | score 0-100 | 0 – 100 | `audience_model` | pre | — |
| `drop_risk_share` | Share of the scene at drop risk. | number | fraction | 0 – 1 | `audience_model` | pre | — |
| `emotion_score` | Emotional impact score. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `rubric_score` | Score on the scene type's rubric. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `memorability` | Memorability score. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `novelty` | Novelty score. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `skippable` | How skippable the scene is. | number | score 0-100 | 0 – 100 | `scene_scores` | pre | — |
| `drag` | Flagged as dragging. | boolean | — | — | `scene_scores` | pre | — |

### Song level (21 features)

#### Music

Songs and background score.

| Feature | Definition | Type | Unit | Range | Source stage | Avail. | AuraPredictor |
|---|---|---|---|---|---|---|---|
| `idx` | 0-based song index in film order. | integer | — | 0 – 100 | `songs_detect` | pre | — |
| `title` | Song title (credits or LLM; often null). | string | — | — | `song_lyrics` | pre | — |
| `start_s` | Song start. | number | s | 0 – 36000 | `songs_detect` | pre | — |
| `duration_s` | Song length. | number | s | 0 – 3600 | `songs_detect` | pre | — |
| `position` | Song start as a share of the runtime. | number | fraction | 0 – 1 | `song_scores` | pre | — |
| `presentation` | performance \| background \| mixed. | string | — | — | `song_video` | pre | — |
| `song_type` | Song type (taxonomy/songs.yaml). | string | — | — | `song_scores` | pre | — |
| `overall` | Overall song score. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `audio_score` | Audio sub-score. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `lyrics_score` | Lyrics sub-score. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `video_score` | Video sub-score. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `placement_score` | Placement sub-score. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `virality` | Predicted virality. | number | score 0-100 | 0 – 100 | `song_scores` | pre | — |
| `hook_strength` | Strength of the hook. | number | 0-1 | 0 – 1 | `song_scores` | pre | — |
| `time_to_hook_s` | Time from the song start to the hook. | number | s | 0 – 3600 | `song_scores` | pre | — |
| `tempo_bpm` | Tempo. | number | bpm | 0 – 300 | `song_audio` | pre | — |
| `energy` | Energy. | number | 0-1 | 0 – 1 | `song_audio` | pre | — |
| `danceability` | Danceability. | number | 0-1 | 0 – 1 | `song_audio` | pre | — |
| `valence` | Musical valence. | number | 0-1 | 0 – 1 | `song_audio` | pre | — |
| `speed_breaker_risk` | Risk the song stalls the film. | number | 0-1 | 0 – 1 | `song_scores` | pre | — |
| `engagement_during` | Mean engagement while the song plays. | number | score 0-100 | 0 – 100 | `audience_model` | pre | — |

<!-- predictor-features:end -->
