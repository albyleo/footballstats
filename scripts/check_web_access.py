"""Verify an HTTPS deployment anonymously. Never follow redirects or print response bodies."""
import argparse
from http.client import HTTPSConnection, HTTPException
import re
from urllib.parse import urlsplit


def verify(origin):
    if not re.fullmatch(r'https://[a-z0-9.-]+', origin):
        raise ValueError('Usa il dominio HTTPS del sito senza percorso.')
    ok = True
    for path in ('/api/providers/report', '/api/premium/report', '/api/premium/forecasting',
                 '/api/export.xlsx', '/mcp', '/providers', '/premium', '/premium/forecasting',
                 '/auth/web/members', '/auth/web/me', '/admin','/ai','/api/ai/options','/api/ai/ask'):
        conn = HTTPSConnection(urlsplit(origin).hostname, timeout=15)
        try:
            post = path in ('/api/export.xlsx', '/mcp','/api/ai/ask')
            conn.request('POST' if post else 'GET', path, body=b'{}' if post else None,
                         headers={'Origin': origin, 'Content-Type': 'application/json'})
            response = conn.getresponse()
            status = response.status
            valid = 'no-store' in response.getheader('Cache-Control', '').lower()
            if path.startswith(('/api/', '/auth/web/')):
                valid &= status == 401 and response.getheader('Content-Type','').startswith('application/json')
            elif path == '/mcp':
                valid &= status == 401 and response.getheader('WWW-Authenticate','').startswith('Bearer ')
            else:
                valid &= status == 303 and response.getheader('Location','').startswith('/login?next=')
        except (OSError, HTTPException):
            valid, status = False, 'errore di rete'
        finally:
            conn.close()
        print('OK' if valid else 'VERIFICARE', path, status)
        ok &= valid
    return ok


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('origin')
    args = parser.parse_args()
    try:
        raise SystemExit(0 if verify(args.origin.rstrip('/')) else 1)
    except ValueError as exc:
        parser.error(str(exc))
