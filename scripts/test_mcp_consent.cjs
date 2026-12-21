// node --test scripts/test_mcp_consent.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');

const page = readFileSync(join(__dirname,'../src/mcp_consent.html'),'utf8');
const js = readFileSync(join(__dirname,'../src/static/mcp-consent.js'),'utf8');
const issuer = 'https://test.supabase.co/auth/v1';
const clients = {claude:'https://claude.ai/api/mcp/auth_callback',
  chatgpt:'https://chatgpt.com/connector/oauth/something'};
const authorization = 'test-authorization-id';
const path = issuer+'/oauth/authorizations/'+authorization;
const user = {id:'sample-user',email:'example@example.test'};

async function login({client='claude',details={},loginStatus=200,detailsStatus=200,result}={}) {
  const el = {},calls = [],redirects = [];
  for (const [,id] of page.matchAll(/ id="([^"]+)"/g)) {
    el[id] = {
      hidden:true,value:'',focus(){},querySelector(){return this;},
      addEventListener(event,fn){this[event]=()=>fn({preventDefault(){},currentTarget:this});}
    };
  }
  const location = new URL('https://mycombo.test/oauth/consent?authorization_id='+authorization);
  location.replace = url=>redirects.push(url);
  const replies = [
    [200,{issuer,publishable:'sb_publishable_sample',clients}],
    [loginStatus,loginStatus===200 ? {user,access_token:'example-token'} :
      {error_code:'invalid_credentials',msg:'private server message'}],
    [detailsStatus,{client:{id:client,name:'MyCombo'},redirect_uri:clients[client],
      authorization_id:authorization,user,scope:'openid offline_access',...details}],
    result
  ];
  const fetch = async (url,options)=>{
    calls.push({url,options});
    const reply = replies.shift();
    if (reply instanceof Error) throw reply;
    const [status,data] = reply;
    return {ok:status===200,status,json:async()=>{
      if (data instanceof Error) throw data;
      return data;
    }};
  };
  runInNewContext(js,{document:{getElementById:id=>el[id]},location,URL,URLSearchParams,fetch});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls[0].url,'/oauth/consent/config');
  el.email.value = user.email;
  el.password.value = 'example-password';
  await el.login.submit();
  assert.equal(el.password.value,'');
  return {el,calls,redirects};
}

for (const client of Object.keys(clients)) {
  test(client+' requires a decision and submits it once to Supabase',async()=>{
    const url = clients[client]+'?code=example-code&state=example-state';
    const {el,calls,redirects} = await login({client,result:[200,{redirect_url:url}]});
    assert.equal(el.approval.hidden,false);
    assert.equal(calls.length,3);
    assert.equal(calls[2].url,path);
    await Promise.all([el.allow.onclick(),el.allow.onclick()]);
    assert.equal(calls.length,4);
    const {url:target,options} = calls[3];
    assert.equal(target,path+'/consent');
    assert.equal(options.method,'POST');
    assert.equal(options.headers.Authorization,'Bearer example-token');
    assert.equal(options.redirect,'error');
    assert.equal(options.referrerPolicy,'no-referrer');
    assert.deepEqual(JSON.parse(options.body),{action:'approve'});
    assert.deepEqual(redirects,[url]);
  });
}

test('denial sends only deny and returns to the registered callback',async()=>{
  const url = clients.claude+'?error=access_denied';
  const {el,calls,redirects} = await login({result:[200,{redirect_url:url}]});
  await el.deny.onclick();
  assert.deepEqual(JSON.parse(calls.at(-1).options.body),{action:'deny'});
  assert.deepEqual(redirects,[url]);
});

test('consent errors distinguish HTTP, unreadable responses, network and callback without leaking details',async()=>{
  for (const [result,expected] of [
    [[400,{error:'invalid_request',msg:'private server message'}],/HTTP 400 · invalid_request/],
    [[401,{error_code:'private server message'}],/HTTP 401/],
    [[403,{}],/HTTP 403/],[[404,{}],/HTTP 404/],[[429,{}],/HTTP 429/],
    [[500,new Error('private server message')],/HTTP 500/],
    [[200,new Error('private server message')],/Risposta inattesa/],
    [new TypeError('private server message'),/Nessuna risposta/],
    [[200,{}],/Destinazione/],
    [[200,{redirect_url:clients.chatgpt+'?code=example-code'}],/Destinazione/],
    [[200,{redirect_url:clients.claude+'#example-token'}],/Destinazione/]
  ]) {
    const {el,calls,redirects} = await login({result});
    await el.allow.onclick();
    assert.match(el.status.textContent,expected);
    assert.doesNotMatch(el.status.textContent,/private|example|authorization-id/);
    assert.equal(el.approval.hidden,true);
    assert.deepEqual(redirects,[]);
    await el.allow.onclick();
    assert.equal(calls.length,4);
  }
});

test('failed login and expired authorization are distinguished before consent',async()=>{
  const bad = await login({loginStatus:400});
  assert.match(bad.el.status.textContent,/Accesso a MyCombo · HTTP 400 · invalid_credentials/);
  assert.equal(bad.el.login.hidden,false);
  const expired = await login({detailsStatus:404});
  assert.match(expired.el.status.textContent,/Verifica OAuth · HTTP 404/);
  assert.equal(expired.el.approval.hidden,true);
  const wrong = await login({details:{redirect_uri:clients.chatgpt}});
  assert.match(wrong.el.status.textContent,/non corrispondente/);
  assert.equal(wrong.el.approval.hidden,true);
});

test('an existing grant can return directly to a registered destination',async()=>{
  const url = clients.claude+'?code=example-code';
  const {redirects,calls} = await login({details:{redirect_url:url}});
  assert.deepEqual(redirects,[url]);
  assert.equal(calls.length,3);
});
