'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const script = name => fs.readFileSync(path.join(__dirname,'../src/static',name+'.js'),'utf8');
const origin = 'https://test.example';
const issuer = 'https://example.supabase.co/auth/v1';

async function login(next, sessionStatus=204, passwordStatus=200) {
  const calls = [], redirects = [];
  let submit;
  const elements = {
    login:{addEventListener:(_,handler)=>{submit=handler;}},
    submit:{disabled:true}, feedback:{}, email:{value:' invited@example.org '}, password:{value:'test-only'}
  };
  const responses = [[200,{issuer,publishable:'public'}],
    [passwordStatus,{access_token:'access',refresh_token:'never-forward'}],[sessionStatus]];
  const fetch = async (url,options)=>{
    calls.push({url,...options});
    const [status,data] = responses.shift();
    return {ok:status<300,status,json:async()=>data};
  };
  vm.runInNewContext(script('web-login'),{fetch,URL,URLSearchParams,
    document:{getElementById:id=>elements[id]},
    location:{origin,hash:'',search:'?next='+encodeURIComponent(next),replace:url=>redirects.push(url)}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(elements.submit.disabled,false);
  await submit({preventDefault(){}});
  assert.equal(elements.password.value,'');
  return {calls, redirects, feedback:elements.feedback.textContent};
}

test('only the issuer receives the password, only the backend receives the short token',async()=>{
  const next = '/premium?team=Roma#matchup';
  const {calls,redirects} = await login(next);
  assert.deepEqual(redirects,[next]);
  assert.deepEqual(calls.map(x=>x.url),['/auth/web/config',issuer+'/token?grant_type=password','/auth/web/session']);
  assert.equal(calls[1].credentials,'omit');
  assert.deepEqual(JSON.parse(calls[1].body),{email:'invited@example.org',password:'test-only'});
  assert.equal(calls[2].headers.Authorization,'Bearer access');
  assert.equal(calls[2].body,undefined);
  assert.ok(calls.every(c=>c.cache==='no-store' && c.redirect==='error'));
  assert.doesNotMatch(JSON.stringify(calls),/never-forward/);
});

test('external targets and non-dashboard pages are ignored',async()=>{
  for (const target of ['//other.example/premium','https://other.example/providers','/oauth/consent','/api/providers/report']) {
    assert.deepEqual((await login(target)).redirects,['/providers']);
  }
});

test('failed login and valid accounts without membership stay on the login screen',async()=>{
  const denied = await login('/premium',403);
  assert.deepEqual(denied.redirects,[]);
  assert.match(denied.feedback,/non abilitato/);
  const failed = await login('/premium',204,400);
  assert.equal(failed.calls.length,2);
  assert.deepEqual(failed.redirects,[]);
});

test('expired session returns to login with filters, logout invalidates the server cookie',async()=>{
  const redirects = [], calls = [];
  const button = {};
  const window = {addEventListener(){}};
  vm.runInNewContext(script('web-session'),{window,
    document:{createElement:()=>button,querySelector:()=>null},
    location:{pathname:'/providers',search:'?league=Serie+A',hash:'',replace:url=>redirects.push(url)},
    fetch:async (url,opts)=>{
      calls.push({url,...opts});
      return opts.method==='DELETE' ? {status:204,ok:true} : {status:401,ok:false};
    }});
  await window.myComboFetch('/api/providers/report');
  assert.equal(calls[0].cache,'no-store');
  assert.equal(new URL(redirects[0],origin).searchParams.get('next'),'/providers?league=Serie+A');
  await button.onclick();
  assert.equal(calls[1].url,'/auth/web/session');
  assert.equal(calls[1].method,'DELETE');
  assert.equal(redirects[1],'/');
});
