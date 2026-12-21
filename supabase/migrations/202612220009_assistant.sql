-- Reserve before inference. No open database connection during a model call.
-- Even failed attempts use a slot. No raw question or credential is stored.
begin;
create table if not exists mcp_api.ai_requests (
  id bigint generated always as identity primary key,
  user_id uuid references auth.users(id) on delete set null,
  utc_day date not null,
  started_at timestamptz not null default clock_timestamp(),
  model text not null check (model in ('qwen','glm')),
  units int not null check (units in (220,40)),
  cache_key text not null check (cache_key ~ '^[0-9a-f]{64}$'),
  finished boolean not null default false,
  answer text check (octet_length(answer)<=8192)
);
revoke all on mcp_api.ai_requests from public,anon,authenticated,mycombo_runtime;
revoke all on sequence mcp_api.ai_requests_id_seq from public,anon,authenticated,mycombo_runtime;

create or replace function mcp_api.ai_access(digest text)
returns uuid language sql stable set search_path = '' as $$
  select m.user_id from mcp_api.web_sessions w join mcp_api.web_members m on m.user_id=w.user_id
   where w.cookie_hash=digest and w.expires_at>now() and m.premium
     and mcp_api.web_active(w.user_id,w.session_id)
$$;
revoke all on function mcp_api.ai_access(text) from public,anon,authenticated,mycombo_runtime;

create or replace function mcp_api.ai_reserve(digest text,requested text,fingerprint text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  uid uuid := mcp_api.ai_access(digest);
  today date;
  personal integer;
  spent integer;
  estimate integer;
  ticket bigint;
  cached text;
  info jsonb;
begin
  if uid is null then return jsonb_build_object('state','denied'); end if;
  if requested is null or requested not in ('status','qwen','glm') or
    (requested<>'status' and (fingerprint is null or fingerprint !~ '^[0-9a-f]{64}$'))
    then return jsonb_build_object('state','invalid'); end if;
  perform pg_advisory_xact_lock(917305,9);
  today := (clock_timestamp() at time zone 'UTC')::date;
  delete from mcp_api.ai_requests where utc_day<today;
  update mcp_api.ai_requests set answer=null where answer is not null
    and started_at<clock_timestamp()-interval '15 minutes';
  select count(*) filter(where user_id=uid),coalesce(sum(units),0) into personal,spent
    from mcp_api.ai_requests where utc_day=today;
  info := jsonb_build_object('day',today,'remaining',greatest(0,5-personal),'budget',greatest(0,9000-spent));
  if requested='status' then return info || jsonb_build_object('state','ready'); end if;
  select answer into cached from mcp_api.ai_requests
    where user_id=uid and model=requested and cache_key=fingerprint and answer is not null
      and started_at>=clock_timestamp()-interval '15 minutes' order by id desc limit 1;
  if found then return info || jsonb_build_object('state','cached','answer',cached); end if;
  if exists(select from mcp_api.ai_requests where user_id=uid and not finished
            and started_at>clock_timestamp()-interval '60 seconds') then
    return info || jsonb_build_object('state','busy');
  end if;
  estimate := case when requested='qwen' then 220 else 40 end;
  if personal>=5 or spent+estimate>9000 then return info || jsonb_build_object('state','limit'); end if;
  insert into mcp_api.ai_requests(user_id,utc_day,model,units,cache_key)
    values(uid,today,requested,estimate,fingerprint) returning id into ticket;
  return jsonb_build_object('state','reserved','ticket',ticket,'remaining',4-personal,
                            'budget',9000-spent-estimate,'day',today);
end $$;

create or replace function mcp_api.ai_finish(digest text,ticket bigint,output_text text)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  update mcp_api.ai_requests set finished=true,answer=output_text
    where id=ticket and user_id=mcp_api.ai_access(digest) and not finished
      and started_at>clock_timestamp()-interval '60 seconds';
  return found;
end $$;
revoke all on function mcp_api.ai_reserve(text,text,text),mcp_api.ai_finish(text,bigint,text)
    from public,anon,authenticated;
grant execute on function mcp_api.ai_reserve(text,text,text),mcp_api.ai_finish(text,bigint,text)
    to mycombo_runtime;
commit;
