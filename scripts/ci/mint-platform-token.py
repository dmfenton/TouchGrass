#!/usr/bin/env python3
# A copy of dmfenton/platform .github/actions/platform-git-access/mint-token.py, which this public
# repository cannot use as an action (actions in a private repository are not reachable from a
# public one). Keep it in step with that file.
"""Mint a one-hour, read-only Platform token for this CI job, with no stored secret.

GitHub OIDC token -> sts:AssumeRoleWithWebIdentity (github-actions-platform-read-<repository>)
-> kms:Sign on the workload GitHub App's imported key -> App JWT (9 minutes)
-> POST /app/installations/<id>/access_tokens, scoped to contents:read on dmfenton/platform.

Standard library only (pull-request containers have python3 but not necessarily the AWS CLI).
Prints the token on stdout for setup.sh, which masks it and keeps it job-scoped. Errors name the
failed step without echoing any response body that could carry a credential.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

REGION = "us-east-1"
ACCOUNT = "573988763875"
OWNER = "dmfenton"
KMS_ALIAS = "alias/fenton-workload-github-app"
GITHUB_API = "https://api.github.com"
# limit: GitHub accepts App JWTs with exp at most 10 minutes after iat.
JWT_LIFETIME_SECONDS = 540
# limit: GitHub recommends backdating iat 60 s for clock drift.
JWT_BACKDATE_SECONDS = 60
# limit: one CI job; the STS session only needs to sign once.
SESSION_SECONDS = 900
# limit: each call is one small request; generous for a busy runner.
HTTP_TIMEOUT_SECONDS = 30

Http = Callable[[urllib.request.Request], dict[str, Any]]


class MintError(RuntimeError):
    pass


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def http_json(request: urllib.request.Request) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise MintError(f"{request.full_url.split('?')[0]} answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise MintError(f"{request.full_url.split('?')[0]} unreachable: {type(error).__name__}") from None


def oidc_token(environ: dict[str, str], http: Http) -> str:
    url = environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
    bearer = environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url or not bearer:
        raise MintError("no GitHub OIDC token: the job needs `permissions: id-token: write`")
    request = urllib.request.Request(
        f"{url}&audience=sts.amazonaws.com", headers={"Authorization": f"Bearer {bearer}"}
    )
    value = http(request).get("value")
    if not isinstance(value, str) or value.count(".") != 2:
        raise MintError("GitHub OIDC token response is malformed")
    return value


def assume_role(role_arn: str, web_identity: str, http: Http) -> dict[str, str]:
    body = urllib.parse.urlencode(
        {
            "Action": "AssumeRoleWithWebIdentity",
            "Version": "2011-06-15",
            "RoleArn": role_arn,
            "RoleSessionName": "platform-git-access",
            "WebIdentityToken": web_identity,
            "DurationSeconds": str(SESSION_SECONDS),
        }
    ).encode()
    request = urllib.request.Request(
        f"https://sts.{REGION}.amazonaws.com/",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    )
    response = http(request)
    try:
        credentials = response["AssumeRoleWithWebIdentityResponse"][
            "AssumeRoleWithWebIdentityResult"
        ]["Credentials"]
        return {
            "access_key": credentials["AccessKeyId"],
            "secret_key": credentials["SecretAccessKey"],
            "session_token": credentials["SessionToken"],
        }
    except (KeyError, TypeError):
        raise MintError("STS answer has no credentials") from None


def sigv4_request(
    credentials: dict[str, str], service: str, target: str, payload: bytes, now: dt.datetime
) -> urllib.request.Request:
    host = f"{service}.{REGION}.amazonaws.com"
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = now.strftime("%Y%m%d")
    headers = {
        "content-type": "application/x-amz-json-1.1",
        "host": host,
        "x-amz-date": amz_date,
        "x-amz-security-token": credentials["session_token"],
        "x-amz-target": target,
    }
    signed = ";".join(sorted(headers))
    canonical = "\n".join(
        [
            "POST",
            "/",
            "",
            "".join(f"{name}:{headers[name]}\n" for name in sorted(headers)),
            signed,
            hashlib.sha256(payload).hexdigest(),
        ]
    )
    scope = f"{day}/{REGION}/{service}/aws4_request"
    to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()]
    )
    key = f"AWS4{credentials['secret_key']}".encode()
    for part in (day, REGION, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={credentials['access_key']}/{scope}, "
        f"SignedHeaders={signed}, Signature={signature}"
    )
    return urllib.request.Request(f"https://{host}/", data=payload, headers=headers, method="POST")


def kms_sign(credentials: dict[str, str], message: bytes, http: Http, now: dt.datetime) -> bytes:
    payload = json.dumps(
        {
            "KeyId": KMS_ALIAS,
            "Message": base64.b64encode(message).decode(),
            "MessageType": "RAW",
            "SigningAlgorithm": "RSASSA_PKCS1_V1_5_SHA_256",
        }
    ).encode()
    response = http(sigv4_request(credentials, "kms", "TrentService.Sign", payload, now))
    try:
        return base64.b64decode(response["Signature"], validate=True)
    except (KeyError, TypeError, ValueError):
        raise MintError("KMS answer has no signature") from None


def app_jwt(app_id: str, issued: float, sign: Callable[[bytes], bytes]) -> str:
    header = b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = {
        "iat": int(issued) - JWT_BACKDATE_SECONDS,
        "exp": int(issued) + JWT_LIFETIME_SECONDS,
        "iss": app_id,
    }
    body = b64url(json.dumps(claims).encode())
    signing_input = f"{header}.{body}".encode()
    return f"{header}.{body}.{b64url(sign(signing_input))}"


def installation_token(installation_id: str, jwt: str, http: Http) -> str:
    request = urllib.request.Request(
        f"{GITHUB_API}/app/installations/{installation_id}/access_tokens",
        data=json.dumps({"repositories": ["platform"], "permissions": {"contents": "read"}}).encode(),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {jwt}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="POST",
    )
    token = http(request).get("token")
    if not isinstance(token, str) or not token:
        raise MintError("GitHub answer has no installation token")
    return token


def role_arn(environ: dict[str, str]) -> str:
    """The caller's per-repository role (ops/infrastructure/workload-github-app.tf) unless given."""
    if environ.get("ROLE_ARN"):
        return environ["ROLE_ARN"]
    owner, _, name = environ.get("GITHUB_REPOSITORY", "").partition("/")
    if owner != OWNER or not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise MintError("ROLE_ARN is empty and GITHUB_REPOSITORY is not a dmfenton repository")
    return f"arn:aws:iam::{ACCOUNT}:role/github-actions-platform-read-{name.lower()}"


def mint(
    environ: dict[str, str],
    http: Http = http_json,
    clock: Callable[[], float] = time.time,
) -> str:
    for name in ("APP_ID", "INSTALLATION_ID"):
        if not environ.get(name):
            raise MintError(f"{name} is empty")
    if not environ["APP_ID"].isdigit() or not environ["INSTALLATION_ID"].isdigit():
        raise MintError("APP_ID and INSTALLATION_ID must be numeric")
    credentials = assume_role(role_arn(environ), oidc_token(environ, http), http)
    issued = clock()
    now = dt.datetime.fromtimestamp(issued, dt.timezone.utc)
    jwt = app_jwt(environ["APP_ID"], issued, lambda message: kms_sign(credentials, message, http, now))
    return installation_token(environ["INSTALLATION_ID"], jwt, http)


def main() -> int:
    try:
        sys.stdout.write(mint(dict(os.environ)) + "\n")
    except MintError as error:
        sys.stderr.write(f"::error::platform-git-access: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
