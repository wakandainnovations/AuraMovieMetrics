export type AnalyzeErrors = Partial<
  Record<'source_path' | 'tmdb_id' | 'profile' | 'audio_stream' | 'disk' | 'form', string>
>;

export function validateAnalyzeForm(path: string, tmdb: string): AnalyzeErrors {
  const errs: AnalyzeErrors = {};
  if (!path.trim()) errs.source_path = 'Enter the full path to the movie file.';
  else if (!path.trim().startsWith('/'))
    errs.source_path = 'Use an absolute path, starting with “/”.';
  if (tmdb.trim() && !/^[1-9]\d*$/.test(tmdb.trim()))
    errs.tmdb_id = 'TMDB id is a positive whole number.';
  return errs;
}
