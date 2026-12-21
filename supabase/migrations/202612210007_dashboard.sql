-- Dashboard membership is independent of OAuth client grants. Keep mcp_api private.
begin;
create table if not exists mcp_api.web_members (
  user_id uuid primary key references auth.users(id) on delete cascade,
  minute_start timestamptz,
  reports integer not null default 0,
  exports integer not null default 0
);
create table if not exists mcp_api.web_sessions (
  cookie_hash text primary key check (cookie_hash ~ '^[0-9a-f]{64}$'),
  user_id uuid not null references mcp_api.web_members(user_id) on delete cascade,
  session_id uuid not null unique,
  expires_at timestamptz not null
);
create index if not exists web_sessions_user on mcp_api.web_sessions(user_id);
revoke all on mcp_api.web_members, mcp_api.web_sessions from public, anon, authenticated, mycombo_runtime;

-- This helper is private even to the runtime role.
create or replace function mcp_api.web_active(uid uuid, sid uuid)
returns boolean language sql stable set search_path = '' as $$
  select exists (
    select 1 from mcp_api.web_members m
      join auth.users u on u.id=m.user_id
      join auth.sessions s on s.user_id=u.id and s.id=sid
    where m.user_id=uid and u.email_confirmed_at is not null
      and u.deleted_at is null and u.is_anonymous is false
      and (u.banned_until is null or u.banned_until<=now())
      and s.oauth_client_id is null and (s.not_after is null or s.not_after>now())
      and (s.aal::text='aal2' or not exists (
        select 1 from auth.mfa_factors f where f.user_id=uid and f.status::text='verified'
      ))
  )
$$;
revoke all on function mcp_api.web_active(uuid,uuid) from public,anon,authenticated,mycombo_runtime;

create or replace function mcp_api.web_login(uid uuid,sid uuid,digest text,expiry timestamptz)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  if expiry is null or expiry<=now() or not mcp_api.web_active(uid,sid) then return false; end if;
  delete from mcp_api.web_sessions where user_id=uid and expires_at<=now();
  insert into mcp_api.web_sessions(cookie_hash,user_id,session_id,expires_at)
    values(digest,uid,sid,least(expiry,now()+interval '1 hour'))
    on conflict do nothing;
  return found;
end $$;

-- Check the session before every read (including cached responses). Counters
-- are atomic per member across browsers, serverless instances and devices.
create or replace function mcp_api.web_admit(digest text,operation text)
returns integer language plpgsql security definer set search_path = '' as $$
declare
  uid uuid;
  bucket timestamptz := date_trunc('minute',clock_timestamp());
begin
  select w.user_id into uid from mcp_api.web_sessions w
   where w.cookie_hash=digest and w.expires_at>now() and mcp_api.web_active(w.user_id,w.session_id);
  if uid is null then return 401; end if;
  if operation='page' then return 200; end if;
  if operation is null or operation not in ('report','export') then return 403; end if;
  update mcp_api.web_members m set
    reports=(case when m.minute_start>=bucket then m.reports else 0 end)+(operation='report')::int,
    exports=(case when m.minute_start>=bucket then m.exports else 0 end)+(operation='export')::int,
    minute_start=greatest(m.minute_start,bucket)
   where m.user_id=uid and (m.minute_start is null or m.minute_start<bucket
      or (operation='report' and m.reports<90) or (operation='export' and m.exports<6));
  if not found then return 429; end if;
  return 200;
end $$;

create or replace function mcp_api.web_logout(digest text)
returns void language sql security definer set search_path = '' as $$
  delete from mcp_api.web_sessions where cookie_hash=digest
$$;
revoke all on function mcp_api.web_login(uuid,uuid,text,timestamptz),
  mcp_api.web_admit(text,text), mcp_api.web_logout(text) from public,anon,authenticated;
grant execute on function mcp_api.web_login(uuid,uuid,text,timestamptz),
  mcp_api.web_admit(text,text), mcp_api.web_logout(text) to mycombo_runtime;
commit;
