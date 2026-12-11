-- DEPRECATED: symbols.csv is now the single source of truth.
-- Run supabase/schema.sql and supabase/functions.sql, then the scanner will
-- synchronize this table automatically at the start of every real scan.
do $$ begin
  raise notice 'seed_symbols.sql is deprecated; run the scanner to synchronize symbols.csv';
end $$;
