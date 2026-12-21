"""One-time owner operations. Nothing in this script is deployed to Vercel."""
import argparse
import json
import os
import re
import secrets
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from psycopg import sql

from supabase_data import ROOT, connect, load_config
from webapp import load_local_storage_config
from mcp_endpoint import ASSISTANTS

ENV = ROOT/'.env.mcp'
MIGRATION = ROOT/'supabase/migrations/202612190004_mcp.sql'
CHATGPT_MIGRATION = ROOT/'supabase/migrations/202612190005_mcp_chatgpt.sql'
CLAUDE_MIGRATION = ROOT/'supabase/migrations/202612210006_mcp_claude.sql'
WEB_MIGRATION = ROOT/'supabase/migrations/202612210007_dashboard.sql'
MEMBERS_MIGRATION = ROOT/'supabase/migrations/202612220008_members.sql'
AI_MIGRATION = ROOT/'supabase/migrations/202612220009_assistant.sql'
CLAUDE_CALLBACK = 'https://claude.ai/api/mcp/auth_callback'


def install_migration(conn, path):
    # Keep DDL and grant in the same transaction. The standalone script has its own.
    body = path.read_text(encoding='utf-8').split('begin;',1)[1].rsplit('commit;',1)[0]
    conn.execute(body,prepare=False)


def has_assistant_registry(conn):
    return conn.execute("SELECT to_regprocedure('mcp_api.assistant_clients(text)') IS NOT NULL").fetchone()[0]


def provision(conn, origin):
    if not re.fullmatch(r'https://[a-z0-9.-]+',origin):
        raise ValueError('Specify --origin https://your-production-domain')
    if ENV.exists():
        raise ValueError('Existing private file. No credentials were changed.')
    reader = urlsplit(os.environ['FOOTBALL_DATABASE_URL'])
    username,sep,project = (reader.username or '').partition('.')
    if (username!='football_reader' or not sep or not re.fullmatch('[a-z0-9]+',project)
            or not reader.hostname.endswith('.pooler.supabase.com') or reader.port!=6543
            or conn.info.user!='postgres.'+project):
        raise ValueError('Check that reader and owner point to the same Supabase project.')
    if conn.execute("select to_regrole('mycombo_runtime') is not null").fetchone()[0]:
        raise ValueError('Runtime role already exists. Provisioning does not rotate passwords.')
    conn.commit()
    password = secrets.token_urlsafe(36)
    runtime = urlunsplit(('postgresql',f'mycombo_runtime.{project}:{password}@{reader.hostname}:6543',
                           reader.path,'sslmode=require',''))
    created = False
    try:
        with conn.transaction():
            for path in (MIGRATION, CHATGPT_MIGRATION, CLAUDE_MIGRATION, WEB_MIGRATION, MEMBERS_MIGRATION, AI_MIGRATION):
                install_migration(conn,path)
            conn.execute(sql.SQL('alter role mycombo_runtime password {}').format(sql.Literal(password)))
            with ENV.open('x',encoding='utf-8') as file:
                created = True
                file.write(f'MCP_RUNTIME_DATABASE_URL={runtime}\nMCP_ORIGIN={origin}\n'
                           f'MCP_ISSUER=https://{project}.supabase.co/auth/v1\n'
                           'MCP_PUBLISHABLE_KEY=\nMCP_OAUTH_CLIENTS={}\n')
    except Exception:
        if created:
            ENV.unlink(missing_ok=True)
        raise
    print('MCP schema initialized. Private settings saved in .env.mcp. Access is disabled.')


def grant_assistant(conn, client_id, user_id=None, *, assistant):
    """Only enable an explicitly named client, in a single transaction."""
    origin = os.environ.get('MCP_ORIGIN','')
    if not client_id or not re.fullmatch(r'https://[a-z0-9.-]+',origin):
        raise ValueError('Servono --client-id e MCP_ORIGIN valido.')
    if os.getenv('MCP_OAUTH_CLIENTS') not in ('chatgpt',ASSISTANTS):
        raise ValueError('La configurazione JSON usa il comando grant.')
    if assistant not in ('chatgpt','claude'):
        raise ValueError('Assistente non riconosciuto.')
    resource = origin+'/mcp'
    with conn.transaction():
        users = conn.execute('''SELECT id FROM auth.users
            WHERE email_confirmed_at IS NOT NULL AND deleted_at IS NULL
              AND is_anonymous IS FALSE AND (banned_until IS NULL OR banned_until <= now())
              AND (%s::uuid IS NULL OR id=%s) LIMIT 2''',[user_id,user_id]).fetchall()
        if len(users) != 1:
            raise ValueError('Specifica --user-id con lo UUID di un utente confermato.')
        uid = users[0][0]
        if not conn.execute('SELECT 1 FROM auth.oauth_clients WHERE id=%s AND deleted_at IS NULL',
                            [client_id]).fetchone():
            raise ValueError('Client OAuth assente. Registralo prima su Supabase.')
        conn.execute('''INSERT INTO mcp_api.grants(user_id,client_id,resource)
                        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''',[uid,client_id,resource])
        if assistant=='claude':
            if not has_assistant_registry(conn):
                install_migration(conn,CLAUDE_MIGRATION)
            if not conn.execute('''SELECT 1 FROM mcp_api.assistant_clients(%s)
                    WHERE client_id=%s AND callback=%s''',[resource,client_id,CLAUDE_CALLBACK]).fetchone():
                raise ValueError('Usa un client manuale dedicato con il solo redirect '+CLAUDE_CALLBACK)
        elif not conn.execute('SELECT 1 FROM mcp_api.chatgpt_clients(%s) WHERE client_id=%s',
                              [resource,client_id]).fetchone():
            raise ValueError('Verifica che il client sia manuale e abbia un solo redirect ufficiale ChatGPT.')
        event = {'claims':{'sub':str(uid),'client_id':str(client_id),'aud':'authenticated'}}
        claims = conn.execute("SELECT mcp_api.access_token_hook(%s::jsonb)->'claims'",
                              [json.dumps(event)]).fetchone()[0]
        if claims.get('mycombo_read') is not True or claims.get('aud') != resource:
            raise ValueError('Verifica del permesso fallita. Nessuna modifica applicata.')
    if assistant=='claude':
        print('Permesso Claude registrato. Pubblica il backend aggiornato e imposta MCP_OAUTH_CLIENTS='
              +ASSISTANTS+' in .env.mcp e su Vercel. Completa il consenso in Claude.')
    else:
        print('ChatGPT autorizzato in sola lettura. Esegui ora il collegamento in ChatGPT.')


def connection_status(conn,resource,*,claude=False):
    """Distinguish a local grant, OAuth approval and actual MCP traffic."""
    name = 'Claude' if claude else 'ChatGPT'
    registry = ('mcp_api.assistant_clients(%s) c ON c.client_id=g.client_id AND c.callback=%s'
                if claude else 'mcp_api.chatgpt_clients(%s) c ON c.client_id=g.client_id')
    params = [resource,CLAUDE_CALLBACK] if claude else [resource]
    row = conn.execute(f'''WITH allowed AS (
        SELECT g.client_id,g.user_id FROM mcp_api.grants g
        JOIN {registry}
        WHERE g.resource=%s
    ), latest AS (
        SELECT CASE WHEN status::text='pending' AND expires_at<=now() THEN 'expired'
                    ELSE status::text END AS state, expires_at, user_id IS NOT NULL AS signed_in
        FROM auth.oauth_authorizations
        WHERE client_id IN (SELECT client_id FROM allowed) AND resource=%s
        ORDER BY created_at DESC LIMIT 1
    )
    SELECT (SELECT state FROM latest), (SELECT expires_at FROM latest), (SELECT signed_in FROM latest),
           (SELECT count(*) FROM auth.oauth_consents c JOIN allowed a USING(client_id,user_id)
            WHERE c.revoked_at IS NULL),
           (SELECT count(*) FROM auth.sessions s JOIN allowed a
              ON a.client_id=s.oauth_client_id AND a.user_id=s.user_id
            WHERE s.not_after IS NULL OR s.not_after>now()),
           (SELECT max(minute_start) FROM mcp_api.usage
            WHERE user_id IN (SELECT user_id FROM allowed))''',params+[resource,resource]).fetchone()
    request,expires,signed_in,consents,sessions,last = row
    print('%s | Ultima richiesta OAuth in archivio: %s | Consensi attivi: %s | Sessioni registrate: %s' %
          (name,request or 'assente',consents,sessions))
    print('Ultima richiesta MCP accettata per gli utenti abilitati (tutti i client):',
          last.isoformat() if last else 'nessuna')
    if request=='pending':
        step = 'decisione sul consenso' if signed_in else 'accesso MyCombo'
        print('Richiesta in attesa di %s. Scadenza %s.' % (step,expires.isoformat()))
        if signed_in and not consents:
            print('Se hai confermato, verifica lo stato HTTP di POST /consent nei log Auth di Supabase.')
    elif consents and not sessions:
        print('Consenso presente senza sessione attiva. Controlla lo scambio del codice OAuth in '+name+'.')
    elif not consents:
        print('Apri MyCombo in '+name+', avvia Connetti e completa Autorizza la lettura nella nuova pagina.')
    elif request=='expired':
        print('Richiesta di collegamento scaduta. Il consenso e la sessione risultano ancora presenti.')
    elif not last:
        print('Prova MyCombo in una nuova chat. Se non funziona, verifica il token hook e i log di /mcp.')


def claude_status(conn,resource):
    """Report registration separately from consent. Never select client credentials."""
    methods = []
    if has_assistant_registry(conn):
        rows = conn.execute('''SELECT c.token_endpoint_auth_method
            FROM mcp_api.assistant_clients(%s) r JOIN auth.oauth_clients c ON c.id=r.client_id
            WHERE r.callback=%s''',[resource,CLAUDE_CALLBACK]).fetchall()
        methods = [row[0] for row in rows]
    print('Client Claude autorizzati nel registro:',len(methods))
    if not methods:
        return
    print('Metodo OAuth Claude:',', '.join(sorted(set(methods))))
    if 'client_secret_basic' in methods:
        print('Se il consenso riesce senza creare una sessione, verifica client_secret_post '
              'per il solo client riservato Claude in Supabase e riprova Connect.')
    if os.getenv('MCP_OAUTH_CLIENTS')=='chatgpt':
        print('Claude escluso localmente. Controlla MCP_OAUTH_CLIENTS anche in Vercel.')
    connection_status(conn,resource,claude=True)


def web_access(conn,action,user_id):
    """Only web-init may infer an identity: the sole existing authorized owner."""
    origin = os.environ.get('MCP_ORIGIN','')
    if not re.fullmatch(r'https://[a-z0-9.-]+',origin):
        raise ValueError('Controlla MCP_ORIGIN.')
    if action not in ('web-init','web-grant','web-revoke','web-status','web-admin-init'):
        raise ValueError('Azione non valida.')
    if action in ('web-grant','web-revoke') and not user_id:
        raise ValueError('Specifica --user-id con lo UUID Supabase.')
    with conn.transaction():
        if action=='web-status':
            conn.execute('SET TRANSACTION READ ONLY')
        present = conn.execute("SELECT to_regclass('mcp_api.web_members') IS NOT NULL").fetchone()[0]
        if action=='web-init':
            if not present:
                install_migration(conn,WEB_MIGRATION)
            if not user_id:
                users = conn.execute('''SELECT DISTINCT user_id FROM mcp_api.grants
                                        WHERE resource=%s LIMIT 2''',[origin+'/mcp']).fetchall()
                if len(users)!=1:
                    raise ValueError('Specifica --user-id per il primo utente abilitato alla dashboard.')
                user_id = users[0][0]
        elif not present:
            raise ValueError('Esegui prima web-init.')
        if action=='web-admin-init':
            install_migration(conn,MEMBERS_MIGRATION)
            if not user_id:
                owners = conn.execute('''SELECT m.user_id FROM mcp_api.web_members m
                    WHERE EXISTS(SELECT 1 FROM mcp_api.grants g WHERE g.user_id=m.user_id AND g.resource=%s)
                    LIMIT 2''',[origin+'/mcp']).fetchall()
                if len(owners)!=1:
                    raise ValueError('Specifica --user-id con lo UUID del proprietario.')
                user_id = owners[0][0]
            count = conn.execute('''UPDATE mcp_api.web_members m SET is_admin=true
                FROM auth.users u WHERE u.id=m.user_id AND m.user_id=%s AND NOT m.suspended
                  AND u.email_confirmed_at IS NOT NULL AND u.deleted_at IS NULL AND NOT u.is_anonymous
                  AND (u.banned_until IS NULL OR u.banned_until<=now())
                  AND NOT EXISTS(SELECT 1 FROM mcp_api.web_members WHERE is_admin AND user_id<>%s)''',
                                 [user_id,user_id]).rowcount
            if count!=1:
                raise ValueError('Verifica il proprietario e gli accessi già abilitati.')
            print('Pannello abilitato per il proprietario. Permessi OAuth invariati.')
            return
        if action=='web-status':
            counts = conn.execute('''SELECT count(*),
                (SELECT count(*) FROM mcp_api.web_sessions w
                  WHERE w.expires_at>now() AND mcp_api.web_active(w.user_id,w.session_id))
                FROM mcp_api.web_members''').fetchone()
            print('Utenti web abilitati: %s | Sessioni web attive: %s' % counts)
        elif action=='web-revoke':
            count = conn.execute('DELETE FROM mcp_api.web_members WHERE user_id=%s',[user_id]).rowcount
            print('Permessi web revocati:',count)
        else:
            if not conn.execute('''SELECT 1 FROM auth.users WHERE id=%s AND email_confirmed_at IS NOT NULL
                    AND deleted_at IS NULL AND is_anonymous IS FALSE
                    AND (banned_until IS NULL OR banned_until<=now())''',[user_id]).fetchone():
                raise ValueError('Utente assente, sospeso o con email non confermata.')
            conn.execute('INSERT INTO mcp_api.web_members(user_id) VALUES (%s) ON CONFLICT DO NOTHING',[user_id])
            print('Accesso web abilitato. Permessi MCP invariati.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['provision','grant','chatgpt','claude','revoke','status','ai-init',
                                           'web-init','web-grant','web-revoke','web-status','web-admin-init'])
    parser.add_argument('--origin')
    parser.add_argument('--user-id',type=UUID)
    parser.add_argument('--client-id',type=UUID)
    args = parser.parse_args()
    load_config()
    load_local_storage_config()
    with connect('FOOTBALL_ADMIN_DATABASE_URL') as conn:
        if args.action=='ai-init':
            with conn.transaction():
                install_migration(conn,AI_MIGRATION)
            print('Budget e cache AI configurati. Nessuna chiamata a Cloudflare.')
            return
        if args.action.startswith('web-'):
            return web_access(conn,args.action,args.user_id)
        if args.action=='provision':
            return provision(conn,args.origin or '')
        if args.action=='status':
            conn.execute('SET TRANSACTION READ ONLY')
            resource = os.getenv('MCP_ORIGIN','')+'/mcp'
            row = conn.execute('''SELECT
                (SELECT count(*) FROM auth.users WHERE email_confirmed_at IS NOT NULL AND deleted_at IS NULL),
                (SELECT count(*) FROM auth.oauth_clients WHERE deleted_at IS NULL),
                (SELECT count(*) FROM mcp_api.grants WHERE resource=%s),
                (SELECT count(*) FROM mcp_api.chatgpt_clients(%s))''',[resource,resource]).fetchone()
            print('Utenti confermati: %s | Client OAuth: %s | Permessi MCP: %s | Client ChatGPT abilitati: %s' % row)
            print('Publishable key locale:', 'presente' if os.getenv('MCP_PUBLISHABLE_KEY','').startswith('sb_publishable_') else 'assente')
            if row[3]:
                connection_status(conn,resource)
            claude_status(conn,resource)
            return
        if args.action in ('chatgpt','claude'):
            return grant_assistant(conn,args.client_id,args.user_id,assistant=args.action)
        if not (args.user_id and args.client_id):
            parser.error('Both --user-id and --client-id are required.')
        if args.action=='revoke':
            print('Revoked:',conn.execute('delete from mcp_api.grants where user_id=%s and client_id=%s',
                                          [args.user_id,args.client_id]).rowcount)
            return
        if not conn.execute('select 1 from auth.users where id=%s and email_confirmed_at is not null',
                            [args.user_id]).fetchone():
            raise ValueError('Confirmed user required.')
        if not conn.execute('select 1 from auth.oauth_clients where id=%s and deleted_at is null',[args.client_id]).fetchone():
            raise ValueError('Register this OAuth client first.')
        origin = os.environ.get('MCP_ORIGIN','')
        if os.environ.get('MCP_OAUTH_CLIENTS') in ('chatgpt',ASSISTANTS):
            raise ValueError('Usa il comando chatgpt o claude per questo ambiente.')
        clients = json.loads(os.environ.get('MCP_OAUTH_CLIENTS','{}'))
        if not re.fullmatch(r'https://[a-z0-9.-]+',origin) or str(args.client_id) not in clients:
            raise ValueError('Complete the client configuration in .env.mcp first.')
        conn.execute('insert into mcp_api.grants(user_id,client_id,resource) values (%s,%s,%s) '
                     'on conflict (client_id,user_id) do update set resource=excluded.resource',
                     [args.user_id,args.client_id,origin+'/mcp'])
        print('Read access granted for this user and client.')


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        # Never print connection failures, parameters or role password statements.
        raise SystemExit('MCP setup failed: '+(str(exc) if type(exc) is ValueError else type(exc).__name__))
