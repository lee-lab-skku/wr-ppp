"""Sign in with ChatGPT for a local public client. Credentials stay with the session layer."""
from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import secrets
import socket
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from . import ai_api


ISSUER = 'https://auth.openai.com'
RESOURCE = 'https://api.openai.com/v1'
_REGISTER = 'dynamic_agent_client'
_SCOPES = 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct'
_CALLBACK = '/auth/callback'
_TIMEOUT = 300
_INVALID = 'ChatGPT 로그인 응답을 검증할 수 없습니다. 다시 로그인하세요.'


class _LoginError(RuntimeError):
    """Messages safe for display. Never expose browser URLs, tokens or provider diagnostics."""


def _check(stop):
    if stop.is_set():
        raise _LoginError('ChatGPT 로그인을 취소했습니다.')


class _Listener(HTTPServer):
    allow_reuse_address = False
    result = None

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # A browser may close its connection while we reply. No request logging.
        pass


class _Callback(BaseHTTPRequestHandler):
    timeout = 1

    def log_message(self, *args):
        pass

    def _reply(self, status):
        message = ('Weekly Report 앱으로 돌아가 로그인 결과를 확인하세요.' if status == 200 else
                   '로그인 요청을 확인할 수 없습니다. Weekly Report 앱에서 다시 시도하세요.')
        body = ('<!doctype html><html lang="ko"><meta charset="utf-8">'
                '<title>Weekly Report</title><h1>Weekly Report</h1><p>' + message + '</p></html>').encode()
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'")
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # Ignore unrelated browser requests (including prefetches) until a
        # callback matches this attempt. Reject duplicate parameters.
        try:
            url = urlsplit(self.path)
            values = parse_qs(url.query, keep_blank_values=True, errors='strict', max_num_fields=20)
            if (self.headers.get_all('Host') != [self.server.authority] or url.scheme or url.netloc
                    or url.path != _CALLBACK or url.fragment or any(len(v) != 1 for v in values.values())
                    or not secrets.compare_digest(values['state'][0].encode(), self.server.state.encode())):
                raise ValueError
        except (ValueError, KeyError):
            self._reply(400)
            return
        self.server.result = {k: v[0] for k, v in values.items()}
        self._reply(200)


def _authorize(host_id, previous, client_id, stop):
    verifier, nonce, state = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    with _Listener(('127.0.0.1', 0), _Callback) as server:
        server.authority = f'127.0.0.1:{server.server_port}'
        server.state = state
        server.timeout = .15
        redirect = f'http://{server.authority}{_CALLBACK}'
        params = dict(client_id=client_id, ext_agent_host_id=host_id, response_type='code',
                      redirect_uri=redirect, scope=_SCOPES, resource=RESOURCE, state=state, nonce=nonce,
                      code_challenge_method='S256', code_challenge=challenge)
        if client_id == _REGISTER:
            params['agent_name_hint'] = 'Weekly Report'
        elif previous:
            if previous.get('id_token'):
                params['id_token_hint'] = previous['id_token']
            if previous.get('access_token') and 'chatgpt.tokens.use.direct' not in previous.get('scopes', []):
                params['prompt'] = 'consent'
        _check(stop)
        try:
            os.startfile(ISSUER + '/api/accounts/authorize?' + urlencode(params))
        except OSError:
            raise _LoginError('기본 브라우저를 열지 못했습니다. Windows의 기본 앱 설정을 확인하세요.') from None
        deadline = time.monotonic() + _TIMEOUT
        while server.result is None:
            _check(stop)
            if time.monotonic() >= deadline:
                raise _LoginError('브라우저 로그인 시간이 초과되었습니다. 다시 시도하세요.')
            server.handle_request()
        result = server.result
    _check(stop)
    if result.get('iss', ISSUER) != ISSUER:
        raise _LoginError(_INVALID)
    if 'error' in result:
        if result['error'] == 'access_denied':
            raise _LoginError('ChatGPT 연결을 승인하지 않았습니다. 기존 설정은 유지됩니다.')
        raise _LoginError('ChatGPT에서 로그인을 승인하지 못했습니다. 다시 시도하세요.')
    issued = result.get('client_id', client_id)
    if (not result.get('code') or issued == _REGISTER or not re.fullmatch(r'[\w.-]{1,512}', issued, re.ASCII)
            or client_id != _REGISTER and issued != client_id):
        raise _LoginError(_INVALID)
    grant = dict(grant_type='authorization_code', client_id=issued, code=result['code'],
                 code_verifier=verifier, redirect_uri=redirect, resource=RESOURCE)
    return grant, nonce


def _decode(value):
    if not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise ValueError
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


def _verify_rs256(jwk, signing_input, signature):
    # Use the existing pythonnet runtime and Windows CNG. The signing
    # algorithm is pinned independently of the untrusted token's header.
    import clr
    clr.AddReference('System.Core')
    from System import Array, Byte
    from System.Security.Cryptography import HashAlgorithmName, RSACng, RSAParameters, RSASignaturePadding

    params = RSAParameters()
    params.Modulus = Array[Byte](_decode(jwk['n']))
    params.Exponent = Array[Byte](_decode(jwk['e']))
    rsa = RSACng()
    try:
        rsa.ImportParameters(params)
        return rsa.KeySize >= 2048 and rsa.VerifyData(
            Array[Byte](signing_input), Array[Byte](signature), HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1)
    finally:
        rsa.Dispose()


def _identity(token, client_id, nonce, stop):
    head, body, signature = token.split('.')
    header = json.loads(_decode(head))
    if header.get('alg') != 'RS256' or not header.get('kid') or 'crit' in header:
        raise _LoginError(_INVALID)
    # Never take an issuer or signing key URL from a token.
    jwks = ai_api.request_json(ISSUER + '/.well-known/jwks.json', {}, stop)
    keys = [key for key in jwks['keys'] if key.get('kid') == header['kid'] and key.get('kty') == 'RSA'
            and key.get('use', 'sig') == 'sig' and key.get('alg', 'RS256') == 'RS256']
    if len(keys) != 1 or not _verify_rs256(keys[0], f'{head}.{body}'.encode('ascii'), _decode(signature)):
        raise _LoginError(_INVALID)
    claims = json.loads(_decode(body))
    audience = claims['aud']
    audiences = audience if isinstance(audience, list) else [audience]
    now = time.time()
    if (claims.get('iss') != ISSUER or client_id not in audiences
            or claims.get('azp', client_id if len(audiences) == 1 else None) != client_id
            or not isinstance(claims.get('sub'), str) or not claims['sub'].strip()
            or not secrets.compare_digest(nonce, claims['nonce'])
            or type(claims['exp']) is not int or claims['exp'] <= now
            or any(type(claims.get(k, 0)) is not int or claims.get(k, 0) > now + 60 for k in ('nbf', 'iat'))):
        raise _LoginError(_INVALID)
    return claims


def _registration(host_id, previous, grant, nonce, tokens, stop):
    client_id = grant['client_id']
    if (tokens.get('token_type', '').lower() != 'bearer' or not isinstance(tokens.get('access_token'), str)
            or not tokens['access_token'] or not isinstance(tokens.get('refresh_token', ''), str)
            or type(tokens.get('expires_in')) is not int or tokens['expires_in'] <= 0):
        raise _LoginError(_INVALID)
    expires_at = int(time.time()) + tokens['expires_in']
    identity = _identity(tokens['id_token'], client_id, nonce, stop)
    if previous and previous['subject'] != identity['sub']:
        raise _LoginError('선택한 계정과 로그인한 계정이 다릅니다. 다른 계정은 새로 추가하세요.')
    scopes = tokens.get('scope', '').split()
    if 'offline_access' in scopes and not tokens.get('refresh_token'):
        raise _LoginError(_INVALID)
    record = dict(issuer=ISSUER, subject=identity['sub'], client_id=client_id, ext_agent_host_id=host_id,
                  email=identity.get('email') if isinstance(identity.get('email'), str) else '',
                  access_token=tokens['access_token'], refresh_token=tokens.get('refresh_token', ''),
                  id_token=tokens['id_token'], token_type='Bearer', scopes=scopes, expires_at=expires_at)
    if type(tokens.get('earliest_refresh_at')) is int:
        record['earliest_refresh_at'] = tokens['earliest_refresh_at']
    return record


def authenticate(host_id, previous, stop, *, on_status=None):
    """Authorize on a worker thread. The caller persists the validated record and checks plan scope."""
    _check(stop)
    try:
        client_id = _REGISTER
        if previous is not None:
            client_id = previous['client_id']
            if (not client_id or client_id == _REGISTER or not previous['subject']
                    or previous.get('issuer', ISSUER) != ISSUER or previous.get('ext_agent_host_id', host_id) != host_id):
                raise _LoginError(_INVALID)
        for attempt in range(2):
            if on_status:
                on_status('브라우저에서 ChatGPT 로그인을 완료하세요.' if not attempt else
                          '이전 인증 코드가 만료되었습니다. 새 브라우저 창에서 다시 로그인하세요.')
            grant, nonce = _authorize(host_id, previous, client_id, stop)
            client_id = grant['client_id']
            if on_status:
                on_status('ChatGPT 계정과 권한 확인 중')
            _check(stop)
            try:
                tokens = ai_api.request_json(ISSUER + '/api/accounts/oauth/token',
                                             {'Content-Type': 'application/x-www-form-urlencoded'}, stop,
                                             data=urlencode(grant).encode('ascii'))
            except ai_api.ApiError as exc:
                if exc.code == 'invalid_grant' and not attempt:
                    continue  # Never retry the same authorization code.
                raise
            _check(stop)
            record = _registration(host_id, previous, grant, nonce, tokens, stop)
            _check(stop)
            return record
    except _LoginError:
        raise
    except ai_api.ApiError:
        _check(stop)
        raise _LoginError('ChatGPT 계정을 확인하지 못했습니다. 네트워크 상태를 확인하고 다시 로그인하세요.') from None
    except Exception:
        _check(stop)
        raise _LoginError(_INVALID) from None
