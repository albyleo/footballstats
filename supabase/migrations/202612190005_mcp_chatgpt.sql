-- Return only the public identifiers needed by the consent page. Never give
-- the web role access to auth.oauth_clients, client secret hashes or user IDs.
begin;
create or replace function mcp_api.chatgpt_clients(target text)
returns table (client_id uuid, callback text)
language sql stable security definer set search_path = '' as $$
  select c.id, c.redirect_uris
  from auth.oauth_clients as c
  where c.deleted_at is null and c.registration_type::text = 'manual'
    and c.redirect_uris ~ '^https://chatgpt[.]com/(connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]+)$'
    and exists (
      select 1 from mcp_api.grants as g
      where g.client_id = c.id and g.resource = target
    )
$$;
revoke all on function mcp_api.chatgpt_clients(text) from public, anon, authenticated;
grant execute on function mcp_api.chatgpt_clients(text) to mycombo_runtime;
commit;
