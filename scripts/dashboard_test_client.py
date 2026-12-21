"""Simulate an admitted dashboard member in the existing report/Excel tests."""
from contextlib import contextmanager
from unittest.mock import patch
from starlette.testclient import TestClient


@contextmanager
def dashboard_client(app):
    import web_auth
    origin = 'https://testserver'
    def admit(sql,params):
        assert 'mcp_api.web_admit' in sql
        assert params[1] in ('page','report','export','premium_page','premium')
        return 200
    with (patch.object(web_auth,'site',return_value=(None,origin,'__Host-mycombo')),
          patch.object(web_auth,'query',side_effect=admit),
          TestClient(app,base_url=origin,headers={'origin':origin}) as client):
        client.cookies.set('__Host-mycombo','a'*43)
        yield client
