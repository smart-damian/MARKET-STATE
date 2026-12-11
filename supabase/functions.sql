-- =============================================================================
-- Database functions the scanner calls. Run once AFTER schema.sql:
-- Supabase dashboard > SQL Editor > New query > paste > Run. Safe to re-run.
--
-- Why functions: a normal "upsert" of the symbols table would have to resend
-- broker_name and asset_class (they are NOT NULL), which would overwrite any
-- name you edited by hand in Supabase. These functions UPDATE only the columns
-- they own, in ONE request, so each timeframe's run touches only its own state.
-- =============================================================================

-- A timeframe run: set that timeframe's state and "updated" time for many tickers.
create or replace function public.apply_scan(tf text, payload jsonb)
returns integer language plpgsql set search_path = public as $$
declare
  n integer;
begin
  -- tf is pasted into the SQL text below, so only these six values are allowed.
  if tf not in ('5m','15m','30m','1h','4h','1d') then
    raise exception 'unknown timeframe: %', tf;
  end if;
  execute format(
    'update public.symbols s
        set state_%1$s = r.state, updated_%1$s = r.ts
       from jsonb_to_recordset($1) as r(ticker text, state text, ts timestamptz)
      where s.ticker = r.ticker', tf)
  using payload;
  get diagnostics n = row_count;
  return n;          -- how many tickers were updated
end $$;

-- The 5m run only: last price, its time, and today's volume.
create or replace function public.apply_prices(payload jsonb)
returns integer language plpgsql set search_path = public as $$
declare
  n integer;
begin
  update public.symbols s
     set last_price = r.last_price, price_updated = r.ts, volume_1d = r.volume_1d
    from jsonb_to_recordset(payload)
         as r(ticker text, last_price double precision, ts timestamptz, volume_1d double precision)
   where s.ticker = r.ticker;
  get diagnostics n = row_count;
  return n;
end $$;

-- Synchronize the complete ticker universe from symbols.csv in one transaction.
-- Current tickers are upserted and marked in-universe. Missing tickers are marked
-- out of universe, but rows and historical levels/events are deliberately retained.
-- A manual active=false pause is never overridden by this synchronization.
create or replace function public.sync_symbols(payload jsonb)
returns integer language plpgsql set search_path = public as $sync$
declare
  n integer;
begin
  if jsonb_typeof(payload) is distinct from 'array' then
    raise exception 'symbol payload must be a non-empty JSON array';
  end if;
  if jsonb_array_length(payload) = 0 then
    raise exception 'symbol payload must be a non-empty JSON array';
  end if;

  if exists (
    select 1
      from jsonb_to_recordset(payload) as r(ticker text, broker_name text, asset_class text)
     group by r.ticker
    having count(*) > 1
  ) then
    raise exception 'symbol payload contains duplicate tickers';
  end if;

  if exists (
    select 1
      from jsonb_to_recordset(payload) as r(ticker text, broker_name text, asset_class text)
     where nullif(btrim(r.ticker), '') is null
        or nullif(btrim(r.broker_name), '') is null
        or nullif(btrim(r.asset_class), '') is null
  ) then
    raise exception 'every symbol requires ticker, broker_name and asset_class';
  end if;

  insert into public.symbols (ticker, broker_name, asset_class, in_universe)
  select r.ticker, r.broker_name, r.asset_class, true
    from jsonb_to_recordset(payload) as r(ticker text, broker_name text, asset_class text)
  on conflict (ticker) do update
    set broker_name = excluded.broker_name,
        asset_class = excluded.asset_class,
        in_universe = true
    where public.symbols.broker_name is distinct from excluded.broker_name
       or public.symbols.asset_class is distinct from excluded.asset_class
       or public.symbols.in_universe is distinct from true;

  get diagnostics n = row_count;

  update public.symbols s
     set in_universe = false
   where s.in_universe = true
     and not exists (
       select 1
         from jsonb_to_recordset(payload) as r(ticker text)
        where r.ticker = s.ticker
     );

  return n;
end;
$sync$;

-- Only the secret service_role key may call them. Functions are open to everyone
-- by default, so remove that access explicitly.
revoke all on function public.apply_scan(text, jsonb) from public, anon, authenticated;
revoke all on function public.apply_prices(jsonb)     from public, anon, authenticated;
revoke all on function public.sync_symbols(jsonb)     from public, anon, authenticated;
grant execute on function public.apply_scan(text, jsonb) to service_role;
grant execute on function public.apply_prices(jsonb)     to service_role;
grant execute on function public.sync_symbols(jsonb)     to service_role;
