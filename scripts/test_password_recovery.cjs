// node --test scripts/test_password_recovery.cjs
// Run both browser scripts with fake DOM and Auth responses, without network access.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');

const script = name => readFileSync(join(__dirname, '../src/static', name+'.js'),'utf8');
const issuer = 'https://test.supabase.co/auth/v1';
const recovery = '#access_token=sample&refresh_token=discard&type=recovery';
const route = '/auth/reset-password';

function landing(suffix) {
  const url = new URL('https://test.example/'+suffix);
  const paths = [];
  url.replace = path => paths.push(path);
  runInNewContext(script('recovery-link'),{location:url,URLSearchParams,
    history:{replaceState:(_,__,path) => paths.push(path)}});
  return paths;
}

async function page(suffix, replies=[]) {
  const elements = {}, calls = [];
  const location = new URL('https://test.example'+route+suffix);
  const html = readFileSync(join(__dirname,'../src/reset_password.html'),'utf8');
  for (const [,id] of html.matchAll(/ id="([^"]+)"/g)) {
    elements[id] = {
      hidden:true, value:'', reset(){}, focus(){}, querySelector(){return this;},
      addEventListener(event,fn){this[event]=() => fn({preventDefault(){}});}
    };
  }
  const document = {getElementById:id=>elements[id]};
  replies = [[200,{issuer,publishable:'sb_publishable_sample'}],...replies];
  const fetch = async (url,options) => {
    calls.push({url,options,path:location.pathname+location.search+location.hash});
    const [status,body] = replies.shift();
    return {ok:status===200 || status===204,status,json:async()=>body};
  };
  runInNewContext(script('reset-password'),{document,location,URLSearchParams,fetch,
    history:{replaceState:(_,__,path) => { location.href = new URL(path,location).href; }},
    window:{addEventListener(){}}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls[0].url,route+'/config');
  assert.equal(calls[0].path,route);
  return {elements,calls};
}

test('homepage preserves regular anchors and forwards only recovery access token',()=>{
  assert.deepEqual(landing('#azienda'),[]);
  assert.deepEqual(landing('#access_token=login&refresh_token=private&type=signup'),['/','/login?confirmed=1']);
  assert.deepEqual(landing(recovery+'&next=https://other.example'),['/',route+'#type=recovery&access_token=sample']);
  assert.deepEqual(landing('#type=invite&access_token=sample&refresh_token=discard'),['/',route+'#type=invite&access_token=sample']);
  assert.deepEqual(landing('#error=access_denied&error_code=otp_expired'),['/',route+'#error_code=otp_expired']);
});

test('invite recipients can choose a private password for their own account',async()=>{
  const {elements:e}=await page('#type=invite&access_token=sample',[[200,{email:'guest@example.com'}]]);
  assert.match(e.heading.textContent,/Benvenuto/);
  assert.equal(e.account.value,'guest@example.com');
  assert.equal(e.update.hidden,false);
});

test('a verified session can submit matching passwords only to Supabase',async()=>{
  const {elements:e,calls}=await page(recovery,[[200,{email:'test@example.com'}],[200,{}],[204]]);
  assert.equal(e.account.value,'test@example.com');
  assert.equal(e.update.hidden,false);
  e.password.value='sample-password';
  e.confirm.value='other';
  await e.update.submit();
  assert.match(e.feedback.textContent,/non coincidono/);
  assert.equal(calls.length,2);
  e.confirm.value=e.password.value;
  await e.update.submit();
  assert.deepEqual(calls.slice(1).map(c=>[c.options.method,c.url]),[
    ['GET',issuer+'/user'],['PUT',issuer+'/user'],['POST',issuer+'/logout?scope=local']]);
  for (const {options} of calls.slice(1)) {
    assert.equal(options.headers.Authorization,'Bearer sample');
    assert.equal(options.redirect,'error');
    assert.equal(options.referrerPolicy,'no-referrer');
  }
  assert.deepEqual(JSON.parse(calls[2].options.body),{password:'sample-password'});
  assert.equal(e.update.hidden,true);
  assert.equal(e.heading.textContent,'Password aggiornata');
});

test('expired or missing sessions only allow a fresh recovery request',async()=>{
  for (const suffix of ['', '#error_code=otp_expired','#type=recovery','#type=signup&access_token=wrong',recovery]) {
    const {elements:e,calls}=await page(suffix,suffix===recovery?[[401],[200]]:[[200]]);
    assert.equal(e.update.hidden,true);
    assert.equal(e.request.hidden,false);
    e.email.value='test@example.com';
    await e.request.submit();
    assert.equal(calls.at(-1).url,issuer+'/recover');
    assert.equal(calls.at(-1).options.headers.Authorization,undefined);
    assert.deepEqual(JSON.parse(calls.at(-1).options.body),{email:e.email.value});
    assert.equal(e.heading.textContent,'Controlla la posta');
  }
});

test('rejected password is retryable, expired token is discarded',async()=>{
  const {elements:e,calls}=await page(recovery,[[200,{email:'test@example.com'}],
    [422,{error_code:'weak_password'}],[401],[429]]);
  e.password.value=e.confirm.value='test';
  await e.update.submit();
  assert.equal(e.update.hidden,false);
  assert.match(e.feedback.textContent,/più lunga/);
  await e.update.submit();
  assert.equal(e.update.hidden,true);
  assert.equal(e.request.hidden,false);
  await e.request.submit();
  assert.match(e.feedback.textContent,/Attendi/);
  assert.equal(calls.at(-1).options.headers.Authorization,undefined);
});
