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
            for path in (MIGRATION, CHATGPT_MIGRATION, CLAUDE_MIGRATION):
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
    )
    SELECT (SELECT status::text FROM auth.oauth_authorizations
            WHERE client_id IN (SELECT client_id FROM allowed) AND resource=%s
            ORDER BY created_at DESC LIMIT 1),
           (SELECT count(*) FROM auth.oauth_consents c JOIN allowed a USING(client_id,user_id)
            WHERE c.revoked_at IS NULL),
           (SELECT count(*) FROM auth.sessions s JOIN allowed a
              ON a.client_id=s.oauth_client_id AND a.user_id=s.user_id
            WHERE s.not_after IS NULL OR s.not_after>now()),
           (SELECT max(minute_start) FROM mcp_api.usage
            WHERE user_id IN (SELECT user_id FROM allowed))''',params+[resource,resource]).fetchone()
    request,consents,sessions,last = row
    print('%s | Ultima richiesta OAuth: %s | Consensi attivi: %s | Sessioni registrate: %s' %
          (name,request or 'assente',consents,sessions))
    print('Ultima richiesta MCP accettata per gli utenti abilitati (tutti i client):',
          last.isoformat() if last else 'nessuna')
    if not consents or not sessions:
        print('Apri MyCombo in '+name+', avvia Connetti e completa Autorizza la lettura nella nuova pagina.')
    elif not last:
        print('Prova MyCombo in una nuova chat. Se non funziona, verifica il token hook e i log di /mcp.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['provision','grant','chatgpt','claude','revoke','status'])
    parser.add_argument('--origin')
    parser.add_argument('--user-id',type=UUID)
    parser.add_argument('--client-id',type=UUID)
    args = parser.parse_args()
    load_config()
    load_local_storage_config()
    with connect('FOOTBALL_ADMIN_DATABASE_URL') as conn:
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
            claude = 0
            if has_assistant_registry(conn):
                claude = conn.execute('SELECT count(*) FROM mcp_api.assistant_clients(%s) WHERE callback=%s',
                                      [resource,CLAUDE_CALLBACK]).fetchone()[0]
            print('Client Claude autorizzati nel registro:',claude)
            if claude:
                if os.getenv('MCP_OAUTH_CLIENTS')=='chatgpt':
                    print('Claude escluso localmente. Controlla MCP_OAUTH_CLIENTS anche in Vercel.')
                connection_status(conn,resource,claude=True)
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
