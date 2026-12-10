"""E*TRADE API client for the option-chain collector: OAuth 1.0a (HMAC-SHA1) + market endpoints.

Secrets: consumer key/secret and OAuth tokens live in the macOS login Keychain (generic passwords,
account "optionanalysis"); consumer key/secret fall back to environment variables. Nothing secret is
ever printed or logged by this module. Keychain writes go through `security -i` with hex-encoded
values, so secrets never appear in a process argument list.

Environments:
  sandbox: consumer key/secret ETRADE_SANDBOX_*; data on https://apisb.etrade.com (canned data)
  prod:    consumer key/secret ETRADE_*;         data on https://api.etrade.com
  The OAuth legs (request_token / access_token / renew) always use https://api.etrade.com.

Access tokens expire at midnight US Eastern and go inactive after 2 hours without use;
renew_access_token reactivates an inactive (not an expired) token. A new day needs a new authorization.
"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import urllib.parse
import uuid

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python 3.8
    from backports.zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')

try:
    from requests_oauthlib import OAuth1Session
    from requests_oauthlib.oauth1_session import TokenRequestDenied
except ImportError:  # fall back to the built-in signer
    OAuth1Session = None
    TokenRequestDenied = Exception
KEYCHAIN_ACCOUNT = 'optionanalysis'
OAUTH_BASE = 'https://api.etrade.com/oauth'
AUTHORIZE_URL = 'https://us.etrade.com/e/t/etws/authorize'
DATA_HOSTS = {'prod': 'https://api.etrade.com', 'sandbox': 'https://apisb.etrade.com'}

# Keychain service names (names only; values are never printed)
SERVICES = {
    'prod': {'key': 'etrade-consumer-key', 'secret': 'etrade-consumer-secret'},
    'sandbox': {'key': 'etrade-sandbox-consumer-key', 'secret': 'etrade-sandbox-consumer-secret'},
}
ENV_VARS = {
    'prod': {'key': 'ETRADE_CONSUMER_KEY', 'secret': 'ETRADE_CONSUMER_SECRET'},
    'sandbox': {'key': 'ETRADE_SANDBOX_CONSUMER_KEY', 'secret': 'ETRADE_SANDBOX_CONSUMER_SECRET'},
}


class ETradeError(Exception):
    pass


class NeedsAuthorization(ETradeError):
    """The stored access token is missing, expired (midnight ET) or rejected: run `authorize`."""


# ---------------------------------------------------------------- Keychain

def kc_get(service):
    """Return the Keychain generic-password value, or None. Never prints it."""
    if sys.platform != 'darwin':
        return None
    r = subprocess.run(['security', 'find-generic-password', '-a', KEYCHAIN_ACCOUNT, '-s', service, '-w'],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return r.stdout.rstrip('\n')


def kc_set(service, value, comment='OptionAnalysis collector'):
    """Create/update a Keychain item. The value is passed hex-encoded on stdin to `security -i`."""
    if sys.platform != 'darwin':
        raise ETradeError("Keychain storage needs macOS")
    cmd = (f'add-generic-password -U -a {KEYCHAIN_ACCOUNT} -s {service} -j "{comment}" '
           f'-X {value.encode().hex()}\n')
    r = subprocess.run(['security', '-i'], input=cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise ETradeError(f"could not write Keychain item {service} (security exit {r.returncode})")


def kc_delete(service):
    if sys.platform == 'darwin':
        subprocess.run(['security', 'delete-generic-password', '-a', KEYCHAIN_ACCOUNT, '-s', service],
                       capture_output=True, text=True)


def _clean(v):
    """E*TRADE keys/secrets are hex strings; drop whitespace and any stray trailing punctuation
    picked up when the value was copied."""
    v = v.strip()
    while v and not v[-1].isalnum():
        v = v[:-1]
    return v


def consumer_credentials(env):
    key = kc_get(SERVICES[env]['key']) or os.environ.get(ENV_VARS[env]['key'])
    secret = kc_get(SERVICES[env]['secret']) or os.environ.get(ENV_VARS[env]['secret'])
    if not key or not secret:
        raise ETradeError(f"E*TRADE {env} consumer key/secret not found (Keychain items "
                          f"{SERVICES[env]['key']} / {SERVICES[env]['secret']}, or env vars "
                          f"{ENV_VARS[env]['key']} / {ENV_VARS[env]['secret']}).")
    return _clean(key), _clean(secret)


def _tok_service(env, kind):
    return f"etrade-{env}-{kind}"


def load_token(env, kind):
    raw = kc_get(_tok_service(env, kind))
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def save_token(env, kind, d):
    kc_set(_tok_service(env, kind), json.dumps(d), comment=f"E*TRADE {env} OAuth {kind} (OptionAnalysis)")


# ---------------------------------------------------------------- OAuth 1.0a

def _enc(v):
    return urllib.parse.quote(str(v), safe='~')


def _requests():
    import requests
    return requests


def _error_summary(resp):
    """Short, secret-free description of an E*TRADE error response (HTML Tomcat page or oauth_problem)."""
    import re
    text = resp.text or ''
    m = re.search(r'oauth_problem=([^&\s<]+)', text)
    if m:
        return f"oauth_problem={m.group(1)}"
    body = re.sub(r'<style.*?</style>', '', text, flags=re.S)
    body = ' '.join(re.sub(r'<[^>]+>', ' ', body).split())
    m = re.search(r'Message\s+(.*?)\s+Description', body)
    msg = m.group(1) if m else body[:160]
    msg = re.sub(r'Token \S+', 'Token <masked>', msg)
    return msg or '(empty body)'


class OAuthSession:
    def __init__(self, env, timeout=30):
        if env not in DATA_HOSTS:
            raise ETradeError(f"unknown E*TRADE env {env!r}")
        self.env = env
        self.timeout = timeout
        self.ck, self.cs = consumer_credentials(env)
        self.token = None
        self.token_secret = ''
        self.http = _requests().Session()
        self.http.headers.update({'Accept': 'application/json'})

    # -- signing
    def _signed(self, method, url, query=None, token=None, token_secret='', extra_oauth=None):
        query = dict(query or {})
        oauth = {
            'oauth_consumer_key': self.ck,
            'oauth_nonce': uuid.uuid4().hex,
            'oauth_signature_method': 'HMAC-SHA1',
            'oauth_timestamp': str(int(time.time())),
            'oauth_version': '1.0',
        }
        if token:
            oauth['oauth_token'] = token
        oauth.update(extra_oauth or {})
        pairs = sorted((_enc(k), _enc(v)) for k, v in list(query.items()) + list(oauth.items()))
        norm = '&'.join(f"{k}={v}" for k, v in pairs)
        base = '&'.join([method.upper(), _enc(url), _enc(norm)])
        key = f"{_enc(self.cs)}&{_enc(token_secret or '')}"
        sig = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
        oauth['oauth_signature'] = sig
        header = 'OAuth ' + ', '.join(f'{k}="{_enc(v)}"' for k, v in sorted(oauth.items()))
        full = url + ('?' + '&'.join(f"{_enc(k)}={_enc(v)}" for k, v in query.items()) if query else '')
        return full, {'Authorization': header}

    def _get(self, url, query=None, token=None, token_secret='', extra_oauth=None):
        full, headers = self._signed('GET', url, query, token, token_secret, extra_oauth)
        try:
            return self.http.get(full, headers=headers, timeout=self.timeout)
        except _requests().RequestException as e:
            raise ETradeError(f"network error: {type(e).__name__}")

    @staticmethod
    def _form(resp):
        return dict(urllib.parse.parse_qsl(resp.text.strip()))

    # -- OAuth legs
    # The token legs use requests-oauthlib's OAuth1Session when it is installed (the approach of E*TRADE's
    # own Python sample and of pyetrade); the hand-rolled signer is the fallback (e.g. system Python 3.9).
    def request_token(self):
        if OAuth1Session is not None:
            sess = OAuth1Session(self.ck, client_secret=self.cs, callback_uri='oob', signature_type='AUTH_HEADER')
            try:
                d = sess.fetch_request_token(f"{OAUTH_BASE}/request_token")
            except TokenRequestDenied as e:
                raise ETradeError(f"request_token failed: HTTP {e.status_code}; {_error_summary(e.response)}")
            except ValueError as e:  # malformed response
                raise ETradeError(f"request_token failed: {type(e).__name__}")
        else:
            r = self._get(f"{OAUTH_BASE}/request_token", extra_oauth={'oauth_callback': 'oob'})
            d = self._form(r)
            if r.status_code != 200 or 'oauth_token' not in d:
                raise ETradeError(f"request_token failed: HTTP {r.status_code}; {_error_summary(r)}")
        return d['oauth_token'], d['oauth_token_secret']

    def authorize_url(self, request_token):
        # Same form as E*TRADE's official sample: authorize_url.format(consumer_key, request_token), i.e. the
        # request token as returned (decoded once), NOT percent-encoded again. Earlier versions sent
        # token=%2B...%2F...%3D; E*TRADE then appears to bind the approval to a different token string, and
        # the access-token leg fails with oauth_problem=token_rejected.
        return f"{AUTHORIZE_URL}?key={self.ck}&token={request_token}"

    def access_token(self, request_token, request_secret, verifier):
        if OAuth1Session is not None:
            sess = OAuth1Session(self.ck, client_secret=self.cs, resource_owner_key=request_token,
                                 resource_owner_secret=request_secret, verifier=verifier.strip(),
                                 signature_type='AUTH_HEADER')
            try:
                d = sess.fetch_access_token(f"{OAUTH_BASE}/access_token")
            except TokenRequestDenied as e:
                raise ETradeError(f"access_token failed: HTTP {e.status_code}; {_error_summary(e.response)}")
            except ValueError as e:
                raise ETradeError(f"access_token failed: {type(e).__name__}")
        else:
            r = self._get(f"{OAUTH_BASE}/access_token", token=request_token, token_secret=request_secret,
                          extra_oauth={'oauth_verifier': verifier.strip()})
            d = self._form(r)
            if r.status_code != 200 or 'oauth_token' not in d:
                raise ETradeError(f"access_token failed: HTTP {r.status_code}; {_error_summary(r)}")
        return d['oauth_token'], d['oauth_token_secret']

    def renew(self):
        r = self._get(f"{OAUTH_BASE}/renew_access_token", token=self.token, token_secret=self.token_secret)
        if r.status_code == 200:
            return True
        raise NeedsAuthorization(f"renew_access_token rejected: HTTP {r.status_code} {r.text[:160]!r}")

    # -- stored access token
    def use_stored_token(self):
        t = load_token(self.env, 'access')
        if not t or not t.get('token') or not t.get('secret'):
            raise NeedsAuthorization(f"no stored E*TRADE {self.env} access token")
        today = dt.datetime.now(ET).date().isoformat()
        if t.get('date_et') != today:
            raise NeedsAuthorization(f"stored E*TRADE {self.env} access token is from {t.get('date_et')} "
                                     "and expired at midnight ET")
        self.token, self.token_secret = t['token'], t['secret']
        return t

    def renew_and_touch(self):
        t = self.use_stored_token()
        self.renew()
        t['renewed_utc'] = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        save_token(self.env, 'access', t)

    # -- signed API calls (JSON)
    def api(self, path, query=None):
        """GET {data host}/v1/{path}.json with the stored access token; returns parsed JSON."""
        url = f"{DATA_HOSTS[self.env]}/v1/{path}.json"
        r = self._get(url, query=query, token=self.token, token_secret=self.token_secret)
        if r.status_code in (401, 403) or 'oauth_problem' in r.text[:200]:
            raise NeedsAuthorization(f"E*TRADE rejected the access token: HTTP {r.status_code} {r.text[:160]!r}")
        if r.status_code == 204 or not r.text.strip():
            return {}
        try:
            data = r.json()
        except ValueError:
            raise ETradeError(f"non-JSON response: HTTP {r.status_code} {r.text[:160]!r}")
        if r.status_code != 200:
            err = (data.get('Error') or {})
            raise ETradeError(f"HTTP {r.status_code} code {err.get('code')}: {str(err.get('message'))[:200]}")
        return data


# ---------------------------------------------------------------- authorize flow

def token_fingerprint(tok):
    """Non-secret fingerprint for logs: first 4 chars + length (request tokens also appear in the authorize URL)."""
    return f"{tok[:4]}...({len(tok)})" if tok else "none"


def begin_authorization(env):
    """Get a request token, persist it in the Keychain, return the authorize URL."""
    s = OAuthSession(env)
    tok, sec = s.request_token()
    save_token(env, 'request', {'token': tok, 'secret': sec,
                                'created_utc': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
    url = s.authorize_url(tok)
    return url, token_fingerprint(tok)


def complete_authorization(env, verifier):
    """Exchange the stored request token + verifier for an access token and store it."""
    rt = load_token(env, 'request')
    if not rt:
        raise ETradeError(f"no pending {env} request token; run `authorize --env {env}` first")
    age_min = None
    try:
        created = dt.datetime.strptime(rt['created_utc'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
        age_min = (dt.datetime.now(dt.timezone.utc) - created).total_seconds() / 60
    except (KeyError, ValueError):
        pass
    s = OAuthSession(env)
    try:
        tok, sec = s.access_token(rt['token'], rt['secret'], verifier)
    except ETradeError as e:
        extra = f" Stored request token {token_fingerprint(rt.get('token'))}"
        extra += f", created {age_min:.1f} min ago" if age_min is not None else ""
        if age_min is not None and age_min > 5:
            extra += " (E*TRADE request tokens are valid for only 5 minutes)"
        extra += (". Use the verification code shown on the page after you click Accept (not the 6-digit sign-in "
                  "security code); only the first one is valid, and each request token works once. Start again: "
                  "chain_collector.py authorize --env " + env)
        raise ETradeError(str(e) + extra)
    save_token(env, 'access', {'token': tok, 'secret': sec,
                               'date_et': dt.datetime.now(ET).date().isoformat(),
                               'obtained_utc': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
    kc_delete(_tok_service(env, 'request'))
    return token_fingerprint(rt.get('token'))


def auth_status(env):
    """Non-secret status summary dict."""
    out = {'env': env}
    for kind in ('key', 'secret'):
        out[f'consumer_{kind}'] = 'in Keychain' if kc_get(SERVICES[env][kind]) else (
            'in env var' if os.environ.get(ENV_VARS[env][kind]) else 'MISSING')
    t = load_token(env, 'access')
    if t:
        today = dt.datetime.now(ET).date().isoformat()
        out['access_token'] = 'valid today' if t.get('date_et') == today else f"expired (from {t.get('date_et')})"
        out['obtained_utc'] = t.get('obtained_utc')
        out['renewed_utc'] = t.get('renewed_utc')
    else:
        out['access_token'] = 'none'
    out['pending_request_token'] = bool(load_token(env, 'request'))
    return out
