-- Private infrastructure. Never expose this schema via the Data API.
begin;
do $$
begin
  if not exists (select from pg_roles where rolname='mycombo_runtime') then
    create role mycombo_runtime login noinherit;
  end if;
end $$;
create schema if not exists mcp_api;
revoke all on schema mcp_api from public, anon, authenticated;
grant usage on schema mcp_api to mycombo_runtime, supabase_auth_admin;

create table if not exists mcp_api.grants (
  client_id uuid not null, user_id uuid not null, resource text not null,
  primary key (client_id,user_id,resource)
);
create table if not exists mcp_api.usage (
  user_id uuid primary key, minute_start timestamptz not null, calls int not null
);
-- A bounded direct-mapped cache. Always check the full key on a slot collision.
create table if not exists mcp_api.cache (
  slot int primary key check(slot between 0 and 511),
  key text not null check(length(key)=64), expires timestamptz not null,
  result jsonb not null check(octet_length(result::text)<=65536)
);
revoke all on all tables in schema mcp_api from public,anon,authenticated,mycombo_runtime;
grant select,insert,update on mcp_api.cache to mycombo_runtime;

-- Install via Authentication > Hooks only after registering a dedicated OAuth client.
-- Preserve unrelated login flows, including the direct sign-in on the consent page.
create or replace function mcp_api.access_token_hook(event jsonb)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  c jsonb := event->'claims';
  client text := coalesce(event->>'client_id',c->>'client_id');
  audience text;
begin
  if client is null then return event; end if;
  select resource into audience from mcp_api.grants
   where client_id::text=client and user_id::text=c->>'sub';
  if audience is not null then
    c := c || jsonb_build_object('aud',audience,'client_id',client,'mycombo_read',true);
    return jsonb_set(event,'{claims}',c);
  end if;
  return event;
end $$;
create unique index if not exists mcp_grant_client_user on mcp_api.grants(client_id,user_id);
revoke all on function mcp_api.access_token_hook(jsonb) from public,anon,authenticated,mycombo_runtime;
grant execute on function mcp_api.access_token_hook(jsonb) to supabase_auth_admin;

-- Check the grant on every request, even a cache hit. One fixed UTC minute
-- per user across clients and instances. Negative results mean denied/limited.
create or replace function mcp_api.admit(uid uuid, cid uuid, target text)
returns bigint language plpgsql security definer set search_path = '' as $$
declare
  current_minute timestamptz := date_trunc('minute',clock_timestamp());
  used integer;
begin
  if not exists(select 1 from mcp_api.grants where user_id=uid and client_id=cid and resource=target)
    then return -1; end if;
  insert into mcp_api.usage as u values(uid,current_minute,1)
  on conflict(user_id) do update set
    calls=case when u.minute_start < current_minute then 1 else u.calls+1 end,
    minute_start=greatest(u.minute_start,current_minute)
  where u.minute_start < current_minute or u.calls < 30
  returning calls into used;
  if used is null then return -2; end if;
  return (select revision from football.dataset_state where id=1);
end $$;
revoke all on function mcp_api.admit(uuid,uuid,text) from public,anon,authenticated;
grant execute on function mcp_api.admit(uuid,uuid,text) to mycombo_runtime;
commit;
