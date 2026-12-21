-- Supabase Auth authenticates the user. Membership and web session lifetime
-- belong to this application. No service-role key is required by the server.
begin;
alter table mcp_api.web_members
  add column if not exists is_admin boolean not null default false,
  add column if not exists premium boolean not null default true,
  add column if not exists suspended boolean not null default false,
  add column if not exists valid_until date,
  add column if not exists last_login timestamptz,
  add column if not exists total_reports bigint not null default 0,
  add column if not exists total_exports bigint not null default 0;
alter table mcp_api.web_sessions add column if not exists absolute_end timestamptz;
create table if not exists mcp_api.web_invites (
  email text primary key check (email=lower(trim(email)) and length(email) between 3 and 254),
  premium boolean not null,
  valid_until date,
  created_at timestamptz not null default now()
);
revoke all on mcp_api.web_invites from public,anon,authenticated,mycombo_runtime;

create or replace function mcp_api.web_active(uid uuid,sid uuid)
returns boolean language sql stable set search_path = '' as $$
  select exists (
    select 1 from mcp_api.web_members m
      join auth.users u on u.id=m.user_id
      join auth.sessions s on s.user_id=u.id and s.id=sid
    where m.user_id=uid and not m.suspended
      and (m.valid_until is null or m.valid_until >= (now() at time zone 'Europe/Rome')::date)
      and u.email_confirmed_at is not null and u.deleted_at is null and u.is_anonymous is false
      and (u.banned_until is null or u.banned_until<=now())
      and s.oauth_client_id is null and (s.not_after is null or s.not_after>now())
      and (s.aal::text='aal2' or not exists (
        select 1 from auth.mfa_factors f where f.user_id=uid and f.status::text='verified'
      ))
  )
$$;

-- Only consume a pending invite after checking the authoritative confirmed
-- email and session. No access decision uses client-provided profile data.
create or replace function mcp_api.web_login_v2(uid uuid,sid uuid,digest text,expiry timestamptz,
                                               provider_name text,remember boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  address text;
  pending mcp_api.web_invites%rowtype;
begin
  if expiry is null or expiry<=now() or provider_name is null
      or provider_name not in ('password','apple','google') then return false; end if;
  select lower(u.email) into address from auth.users u
    join auth.sessions s on s.user_id=u.id and s.id=sid
   where u.id=uid and u.email_confirmed_at is not null and u.deleted_at is null
     and u.is_anonymous is false and (u.banned_until is null or u.banned_until<=now())
     and s.oauth_client_id is null and (s.not_after is null or s.not_after>now())
     and (s.aal::text='aal2' or not exists (
       select 1 from auth.mfa_factors f where f.user_id=uid and f.status::text='verified'
     ));
  if address is null then return false; end if;
  if provider_name<>'password' and not exists(
     select 1 from auth.identities i where i.user_id=uid and i.provider=provider_name
       and lower(i.email)=address and i.identity_data->>'email_verified'='true'
  ) then return false; end if;
  if not exists(select 1 from mcp_api.web_members where user_id=uid) then
    delete from mcp_api.web_invites where email=address
      and (valid_until is null or valid_until >= (now() at time zone 'Europe/Rome')::date)
      returning * into pending;
    if not found then return false; end if;
    insert into mcp_api.web_members(user_id,premium,valid_until)
      values(uid,pending.premium,pending.valid_until) on conflict do nothing;
  end if;
  perform 1 from mcp_api.web_members where user_id=uid for update;
  if not mcp_api.web_active(uid,sid) then return false; end if;
  delete from mcp_api.web_sessions where user_id=uid and expires_at<=now();
  insert into mcp_api.web_sessions(cookie_hash,user_id,session_id,expires_at,absolute_end)
    values(digest,uid,sid,
      case when remember then now()+interval '7 days' else least(expiry,now()+interval '1 hour') end,
      case when remember then now()+interval '30 days' end) on conflict do nothing;
  if not found then return false; end if;
  update mcp_api.web_members set last_login=now() where user_id=uid;
  return true;
end $$;

create or replace function mcp_api.web_admit(digest text,operation text)
returns integer language plpgsql security definer set search_path = '' as $$
declare
  member mcp_api.web_members%rowtype;
  bucket timestamptz := date_trunc('minute',clock_timestamp());
  is_export boolean := operation='export';
begin
  select m.* into member from mcp_api.web_sessions w join mcp_api.web_members m on m.user_id=w.user_id
   where w.cookie_hash=digest and w.expires_at>now() and mcp_api.web_active(w.user_id,w.session_id);
  if not found then return 401; end if;
  if operation is null or operation not in ('page','premium_page','admin','report','premium','export')
     or (operation='admin' and not member.is_admin)
     or (operation in ('premium','premium_page') and not member.premium) then return 403; end if;
  -- Sliding idle expiry, bounded by the original deadline. A session must
  -- still exist in Supabase at every access, including cache hits.
  update mcp_api.web_sessions set expires_at=least(absolute_end,now()+interval '7 days')
    where cookie_hash=digest and absolute_end is not null and expires_at>now()
      and expires_at<now()+interval '7 days' - interval '5 minutes' and expires_at<absolute_end;
  if operation in ('page','premium_page','admin') then return 200; end if;
  update mcp_api.web_members m set
    reports=(case when m.minute_start>=bucket then m.reports else 0 end)+(not is_export)::int,
    exports=(case when m.minute_start>=bucket then m.exports else 0 end)+is_export::int,
    total_reports=total_reports+(not is_export)::int, total_exports=total_exports+is_export::int,
    minute_start=greatest(m.minute_start,bucket)
   where m.user_id=member.user_id and (m.minute_start is null or m.minute_start<bucket
      or (not is_export and m.reports<90) or (is_export and m.exports<6));
  if not found then return 429; end if;
  return 200;
end $$;

create or replace function mcp_api.web_manage(digest text,action text,addresses text[],allow_premium boolean,deadline date)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor mcp_api.web_members%rowtype;
  target uuid;
  changed integer := 0;
  today date := (now() at time zone 'Europe/Rome')::date;
begin
  select m.* into actor from mcp_api.web_sessions w join mcp_api.web_members m on m.user_id=w.user_id
    where w.cookie_hash=digest and w.expires_at>now() and mcp_api.web_active(w.user_id,w.session_id);
  if not found then return jsonb_build_object('status',401); end if;
  if action='me' then return jsonb_build_object('admin',actor.is_admin,'premium',actor.premium); end if;
  if not actor.is_admin then return jsonb_build_object('status',403); end if;
  if action='list' then
    return jsonb_build_object('today',today,'members',coalesce((
      select jsonb_agg(jsonb_build_object('email',u.email,'admin',m.is_admin,'premium',m.premium,
        'until',m.valid_until,'last',m.last_login,'reports',m.total_reports,'exports',m.total_exports,
        'suspended',m.suspended,'sessions',(select count(*) from mcp_api.web_sessions s
          where s.user_id=u.id and s.expires_at>now() and mcp_api.web_active(u.id,s.session_id)),
        'connectors',(select count(*) from mcp_api.grants g where g.user_id=u.id))
        order by m.is_admin desc,u.email) from mcp_api.web_members m join auth.users u on u.id=m.user_id
    ),'[]'::jsonb),'pending',coalesce((
      select jsonb_agg(jsonb_build_object('email',email,'premium',premium,'until',valid_until)
        order by created_at desc,email) from mcp_api.web_invites
    ),'[]'::jsonb));
  end if;
  if addresses is null or cardinality(addresses) not between 1 and 50
     or exists(select 1 from unnest(addresses) a where a is null or length(a)>254
       or a<>lower(trim(a)) or a !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$')
     or (action in ('allow','update') and (deadline<today or allow_premium is null))
     then return jsonb_build_object('status',400); end if;
  if action='allow' then
    insert into mcp_api.web_invites(email,premium,valid_until)
      select a,allow_premium,deadline from unnest(addresses) a
       where not exists(select 1 from mcp_api.web_members m join auth.users u on u.id=m.user_id
         where lower(u.email)=a) on conflict do nothing;
    get diagnostics changed = row_count;
    return jsonb_build_object('changed',changed);
  end if;
  if cardinality(addresses)<>1 then return jsonb_build_object('status',400); end if;
  if action='cancel' then
    delete from mcp_api.web_invites where email=addresses[1];
  else
    select m.user_id into target from mcp_api.web_members m join auth.users u on u.id=m.user_id
     where lower(u.email)=addresses[1] and not m.is_admin for update of m;
    if not found then return jsonb_build_object('status',403); end if;
    if action='update' then
      update mcp_api.web_members set premium=allow_premium,valid_until=deadline where user_id=target;
    elsif action in ('suspend','restore','logout') then
      if action<>'logout' then
        update mcp_api.web_members set suspended=(action='suspend') where user_id=target;
      end if;
      delete from mcp_api.web_sessions where user_id=target;
    else return jsonb_build_object('status',400);
    end if;
  end if;
  return jsonb_build_object('changed',1);
end $$;

revoke all on function mcp_api.web_login_v2(uuid,uuid,text,timestamptz,text,boolean),
  mcp_api.web_manage(text,text,text[],boolean,date) from public,anon,authenticated;
grant execute on function mcp_api.web_login_v2(uuid,uuid,text,timestamptz,text,boolean),
  mcp_api.web_manage(text,text,text[],boolean,date) to mycombo_runtime;
commit;
