// The dashboard sends implicit recovery links to the Site URL. Only forward
// the short-lived access token, never the refresh token or an external URL.
(() => {
  'use strict';
  if (!location.hash && !location.search) return;
  const fragment = new URLSearchParams(location.hash.slice(1));
  const query = new URLSearchParams(location.search);
  const type = fragment.get('type');
  const recovery = type === 'recovery' || type === 'invite';
  const expired = [fragment, query].some(p => p.get('error_code') === 'otp_expired');
  if (type==='signup' && fragment.has('access_token') && !expired && !fragment.has('error')) {
    history.replaceState(null,'',location.pathname);
    location.replace('/login?confirmed=1');
    return;
  }
  if (!recovery && !expired && query.get('type') !== 'recovery') return;
  const token = recovery && !expired && !fragment.has('error') && fragment.get('access_token');
  history.replaceState(null, '', location.pathname);
  location.replace('/auth/reset-password#' + (token
    ? new URLSearchParams({type, access_token:token}).toString()
    : 'error_code=otp_expired'));
})();
