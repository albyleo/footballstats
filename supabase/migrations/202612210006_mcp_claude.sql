-- Opt-in registry. Keep the ChatGPT-only function unchanged for existing deployments.
begin;
create or replace function mcp_api.assistant_clients(target text)
returns table (client_id uuid, callback text)
language sql stable security definer set search_path = '' as $$
  select c.client_id, c.callback from mcp_api.chatgpt_clients(target) as c
  union all
  select c.id, c.redirect_uris
  from auth.oauth_clients as c
  where c.deleted_at is null and c.registration_type::text = 'manual'
    and c.redirect_uris = 'https://claude.ai/api/mcp/auth_callback'
    and exists (
      select 1 from mcp_api.grants as g
      where g.client_id = c.id and g.resource = target
    )
$$;
revoke all on function mcp_api.assistant_clients(text) from public, anon, authenticated;
grant execute on function mcp_api.assistant_clients(text) to mycombo_runtime;
commit;
