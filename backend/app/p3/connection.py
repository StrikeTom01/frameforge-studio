"""Local-only connection and short-lived, project-bound cost approvals."""
import hashlib
import secrets
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from .ningke import credential, normalize

quotes: dict[str, dict] = {}


def credential_id():
    return hashlib.sha256(credential().encode()).hexdigest()


def require_local(request: Request):
    if not request.client or request.client.host not in {'127.0.0.1', '::1', 'testclient'}:
        raise HTTPException(403, '真实模型操作仅允许本机访问')
    if request.url.hostname not in {'127.0.0.1', 'localhost', '::1', 'testserver'}:
        raise HTTPException(403, '请求 Host 不是本机地址')
    origin = request.headers.get('origin')
    if origin and origin not in {str(request.base_url).rstrip('/'), 'http://127.0.0.1:5173', 'http://localhost:5173'}:
        raise HTTPException(403, '不接受其它网站发起的模型操作')
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, '不接受跨站模型操作')


def issue_quote(project_id, revision, parameters, price):
    timestamp = time.time()
    for key in list(quotes):
        if quotes[key]['expires_at'] < timestamp:
            del quotes[key]
    if len(quotes) >= 500:
        raise HTTPException(429, '待确认估价过多，请稍后重试')
    ticket = secrets.token_urlsafe(24)
    quotes[ticket] = dict(project_id=project_id, revision=revision, parameters=normalize(parameters),
                          shot_id=parameters.get('shot_id'),
                          binding_digest=parameters.get('binding_digest'),
                          credential_id=credential_id(), expires_at=timestamp + 300, **price)
    return dict(quote_id=ticket, expires_in_seconds=300, **price)


def validate_quote(ticket, project_id, revision, parameters, confirmed, maximum):
    item = quotes.get(ticket or '')
    if not confirmed or not item or item['expires_at'] < time.time():
        raise HTTPException(409, '请先获取实时估价，再确认本次费用')
    if (item['project_id'] != project_id or item['revision'] != revision
            or item.get('shot_id') != parameters.get('shot_id')
            or item.get('binding_digest') != parameters.get('binding_digest')
            or item['parameters'] != normalize(parameters) or item['credential_id'] != credential_id()):
        raise HTTPException(409, '项目、参数或连接已变化，请重新估价')
    # None means no additional user cap; the exact quote still requires confirmation.
    if maximum is not None and maximum < item['maximum_rmb']:
        raise HTTPException(409, '费用上限低于网关估价上界，未提交生成')
    return item
