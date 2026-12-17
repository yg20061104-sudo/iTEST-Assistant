"""Public-client OAuth/OIDC, using the documented OpenAI endpoints only."""

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import jwt
import requests

from .errors import PlanError, response_error
from .storage import CredentialStore

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
APP_NAME = "iTEST Local Assistant"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"


class LoginAttempt:
    """A single loopback login. No tokens, callback URLs, or codes are logged."""

    def __init__(self, host_id, previous=None):
        self.previous = previous or {}
        self.state = secrets.token_urlsafe(32)
        self.nonce = secrets.token_urlsafe(32)
        self.verifier = secrets.token_urlsafe(64)
        self.host_id = host_id

    def authorization_url(self, redirect_uri):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        values = {
            "client_id": self.previous.get("client_id") or "dynamic_agent_client",
            "ext_agent_host_id": self.host_id,
            "response_type": "code", "redirect_uri": redirect_uri,
            "scope": SCOPES, "resource": RESOURCE,
            "state": self.state, "nonce": self.nonce,
            "code_challenge_method": "S256", "code_challenge": challenge,
        }
        if self.previous.get("client_id"):
            if self.previous.get("id_token"):
                values["id_token_hint"] = self.previous["id_token"]
            if self.previous.get("email"):
                values["login_hint"] = self.previous["email"]
        else:
            values["agent_name_hint"] = APP_NAME
        return AUTHORIZE + "?" + urlencode(values)

    def validate_callback(self, query):
        values = parse_qs(query, keep_blank_values=True)
        for key in ("state", "code", "client_id", "error"):
            if len(values.get(key, [])) > 1:
                raise PlanError("登录回调包含重复参数，请重新登录。", "invalid_callback")
        if not hmac.compare_digest(values.get("state", [""])[0], self.state):
            raise PlanError("登录回调校验失败，请回到正确的授权页面。", "invalid_state")
        if values.get("error"):
            raise PlanError("本次 ChatGPT 授权被取消或拒绝，可在连接窗口重新登录。", "access_denied")
        code = values.get("code", [""])[0]
        client_id = values.get("client_id", [""])[0]
        previous_id = self.previous.get("client_id")
        if previous_id:
            if client_id and client_id != previous_id:
                raise PlanError("返回的 ChatGPT 注册与所选账号不匹配。", "client_mismatch")
            client_id = previous_id
        if not code or not client_id or client_id == "dynamic_agent_client":
            raise PlanError("ChatGPT 注册未完成，缺少授权码或已签发的客户端标识。", "incomplete_registration")
        return code, client_id

    def receive(self, cancel=None, timeout=180, browser_open=webbrowser.open):
        attempt = self
        outcome = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path != "/auth/callback":
                    self.send_error(404)
                    return
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                    self.send_error(400)
                    return
                try:
                    value = attempt.validate_callback(parsed.query)
                    outcome["result"] = value
                    message = "授权已返回应用。请关闭此页面并回到 iTEST 助手查看连接结果。"
                except PlanError as exc:
                    # A stray/wrong-state request must not consume the real attempt.
                    if exc.code == "invalid_state":
                        self.send_error(400)
                        return
                    outcome["error"] = exc
                    message = "授权未完成。请回到 iTEST 助手查看提示。"
                content = ("<!doctype html><meta charset=utf-8><title>iTEST ChatGPT</title><p>" + message + "</p>").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'none'")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.timeout = 0.25
            redirect_uri = f"http://127.0.0.1:{server.server_port}/auth/callback"
            if not browser_open(self.authorization_url(redirect_uri)):
                raise PlanError("无法打开系统浏览器，请检查默认浏览器后重新登录。", "browser_error")
            deadline = time.monotonic() + timeout
            while not outcome:
                if cancel is not None and cancel.is_set():
                    raise PlanError("已取消 ChatGPT 登录。", "cancelled")
                if time.monotonic() > deadline:
                    raise PlanError("登录等待超时，请重新点击 Continue with ChatGPT。", "login_timeout")
                server.handle_request()
        if "error" in outcome:
            raise outcome["error"]
        return (*outcome["result"], redirect_uri)


class AccountManager:
    def __init__(self, store=None, session=None):
        self.store = store or CredentialStore()
        self.session = session or requests.Session()
        self._discovery = None

    def _json(self, method, url, **kwargs):
        try:
            response = self.session.request(method, url, timeout=(15, 45), **kwargs)
        except requests.RequestException:
            raise PlanError("无法连接 OpenAI 官方服务，请检查网络后重试。", "network_error") from None
        if not response.ok:
            raise response_error(response)
        try:
            return response.json()
        except ValueError:
            raise PlanError("OpenAI 服务返回了无法解析的响应。", "invalid_response") from None

    def discovery(self):
        if self._discovery is None:
            data = self._json("GET", ISSUER + "/.well-known/openid-configuration")
            if data.get("issuer") != ISSUER:
                raise PlanError("OpenAI 身份服务的签发者校验失败。", "issuer_mismatch")
            for key in ("jwks_uri", "revocation_endpoint"):
                if data.get(key):
                    parsed = urlparse(data[key])
                    if parsed.scheme != "https" or parsed.netloc != "auth.openai.com":
                        raise PlanError("OpenAI 身份服务返回了非预期的端点。", "invalid_discovery")
            self._discovery = data
        return self._discovery

    def validate_identity(self, token, client_id, nonce=None, subject=None):
        try:
            discovery = self.discovery()
            jwks = self._json("GET", discovery["jwks_uri"])
            header = jwt.get_unverified_header(token)
            if header.get("alg") not in {"RS256", "ES256"}:
                raise ValueError("algorithm")
            key_data = next(k for k in jwks["keys"] if k.get("kid") == header.get("kid"))
            key = jwt.PyJWK.from_dict(key_data)
            claims = jwt.decode(token, key.key, algorithms=[header["alg"]], audience=client_id,
                                issuer=ISSUER, options={"require": ["exp", "iat", "sub", "iss", "aud"]})
            if nonce is not None and not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
                raise ValueError("nonce")
            if subject is not None and claims["sub"] != subject:
                raise ValueError("subject")
            return claims
        except (jwt.PyJWTError, ValueError, KeyError, StopIteration, TypeError):
            raise PlanError("ChatGPT 身份签名或账号校验失败，未保存本次授权。", "invalid_identity") from None

    def login(self, profile_id=None, cancel=None, browser_open=webbrowser.open):
        previous = self.store.load(profile_id) if profile_id else None
        registration = previous
        for retry in range(2):
            attempt = LoginAttempt(self.store.host_id, registration)
            code, client_id, redirect_uri = attempt.receive(cancel=cancel, browser_open=browser_open)
            if cancel is not None and cancel.is_set():
                raise PlanError("已取消 ChatGPT 登录。", "cancelled")
            try:
                data = self._json("POST", TOKEN, data={
                    "grant_type": "authorization_code", "client_id": client_id, "code": code,
                    "code_verifier": attempt.verifier, "redirect_uri": redirect_uri, "resource": RESOURCE,
                })
                break
            except PlanError as exc:
                if exc.code != "invalid_grant" or retry:
                    raise
                # Retry the authorization, never the used code; preserve the issued client.
                registration = dict(previous or {}, client_id=client_id)
        claims = self.validate_identity(data.get("id_token", ""), client_id, attempt.nonce,
                                        previous.get("subject") if previous else None)
        if cancel is not None and cancel.is_set():
            raise PlanError("已取消 ChatGPT 登录，未保存本次授权。", "cancelled")
        if not data.get("access_token") or str(data.get("token_type", "")).lower() != "bearer":
            raise PlanError("授权响应中没有可用的访问凭据。", "incomplete_registration")
        record = {
            "issuer": ISSUER, "subject": claims["sub"], "email": claims.get("email", ""),
            "client_id": client_id, "ext_agent_host_id": self.store.host_id,
            "id_token": data["id_token"], "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token", ""), "scopes": data.get("scope", "").split(),
            "expires_at": time.time() + float(data.get("expires_in", 3600)),
        }
        return self.store.save(record)

    def access_token(self, profile_id):
        with self.store.locked():
            record = self.store.load(profile_id)
            if "chatgpt.tokens.use.direct" not in record.get("scopes", []):
                raise PlanError("已登录，但未授权此应用使用 ChatGPT 账号额度。请重新授权。", "plan_not_enabled")
            if not record.get("access_token"):
                raise PlanError("此账号已断开，请重新登录。", "login_required")
            if record.get("expires_at", 0) > time.time() + 90:
                return record["access_token"]
            if not record.get("refresh_token"):
                raise PlanError("授权已到期，请重新登录该 ChatGPT 账号。", "login_required")
            data = self._json("POST", TOKEN, data={
                "grant_type": "refresh_token", "client_id": record["client_id"],
                "refresh_token": record["refresh_token"], "resource": RESOURCE,
            })
            if not data.get("access_token"):
                raise PlanError("授权续期未返回访问凭据，请重新登录。", "invalid_refresh")
            if data.get("id_token"):
                self.validate_identity(data["id_token"], record["client_id"], subject=record["subject"])
                record["id_token"] = data["id_token"]
            record.update(access_token=data["access_token"],
                          refresh_token=data.get("refresh_token") or record["refresh_token"],
                          expires_at=time.time() + float(data.get("expires_in", 3600)))
            if "scope" in data:
                record["scopes"] = data["scope"].split()
            self.store.save(record)
            if "chatgpt.tokens.use.direct" not in record["scopes"]:
                raise PlanError("续期后未获准使用 ChatGPT 额度，请重新授权。", "plan_not_enabled")
            return record["access_token"]

    def logout(self, profile_id):
        confirmed = True
        with self.store.locked():
            record = self.store.load(profile_id)
            if record.get("refresh_token"):
                try:
                    endpoint = self.discovery().get("revocation_endpoint")
                    if not endpoint:
                        raise PlanError("未找到撤销端点。", "revocation_unavailable")
                    for attempt in range(2):
                        response = self.session.post(endpoint, data={
                            "token": record["refresh_token"], "token_type_hint": "refresh_token",
                            "client_id": record["client_id"],
                        }, timeout=(15, 20))
                        if response.status_code == 200:
                            break
                        if response.status_code < 500:
                            raise response_error(response)
                        if attempt == 0:
                            time.sleep(0.5)
                    else:
                        confirmed = False
                except (requests.RequestException, PlanError):
                    confirmed = False
            for key in ("access_token", "refresh_token", "id_token"):
                record.pop(key, None)
            record["scopes"] = []
            self.store.save(record)
        return confirmed
