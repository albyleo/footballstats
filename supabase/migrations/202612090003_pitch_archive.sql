begin;
create table if not exists football.pitch_match_archive (
  fixture_id text primary key,
  csv_fixture text not null unique,
  payload jsonb not null check (jsonb_typeof(payload) = 'object'),
  acquired_at timestamptz not null default now()
);
alter table football.pitch_match_archive enable row level security;
do $$ begin
  if not exists (select from pg_policies where schemaname='football' and tablename='pitch_match_archive' and policyname='reader_select') then
    create policy reader_select on football.pitch_match_archive for select to football_reader using (true);
    create policy importer_write on football.pitch_match_archive for all to football_importer using (true) with check (true);
  end if;
end $$;
grant select on football.pitch_match_archive to football_reader;
grant select,insert,update on football.pitch_match_archive to football_importer;
commit;
