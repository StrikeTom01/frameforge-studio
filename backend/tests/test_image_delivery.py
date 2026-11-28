"""Strict fake-IP CDN transport and real result-shape regressions; offline only."""
import asyncio
from copy import deepcopy
import io
import json
from pathlib import Path
import socket
import ssl

import httpx
from PIL import Image
import pytest
from backend.app.image_generation.provider import H3ImageProvider
from backend.app.p3.providers import ProviderError


@pytest.fixture
def proxy_env(monkeypatch):
    for name in ('HTTPS_PROXY','https_proxy','HTTP_PROXY','http_proxy','NO_PROXY','no_proxy','ALL_PROXY','all_proxy'):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setenv('HTTPS_PROXY','http://127.0.0.1:7890')
    monkeypatch.setenv('NO_PROXY','*')
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,0,'',('198.18.0.114',443))])


def test_exact_cdn_fake_ip_uses_explicit_proxy_even_when_no_proxy_star(proxy_env,monkeypatch,tmp_path):
    import backend.app.image_generation.provider as module
    monkeypatch.setattr(module,'DATA_DIR',tmp_path)
    data=io.BytesIO();Image.new('RGB',(128,128),'blue').save(data,'PNG')
    seen=[];requests=[]
    def handler(request):
        requests.append(request)
        assert request.url.host=='cdn.token6688.com'
        assert request.method=='GET' and request.headers['host']=='cdn.token6688.com'
        assert 'authorization' not in request.headers
        return httpx.Response(200,content=data.getvalue())
    def client(**kwargs):
        seen.append(dict(kwargs))
        # Capture production proxy arguments; offline MockTransport replaces the tunnel.
        kwargs.pop('proxy',None)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler),**kwargs)
    provider=H3ImageProvider();monkeypatch.setattr(provider,'_client',client)
    output=asyncio.run(provider._download_image('https://cdn.token6688.com/original.png','same-job'))
    assert output['width']==128 and len(requests)==1
    assert seen[0]['proxy']=='http://127.0.0.1:7890' and seen[0]['trust_env'] is False
    assert seen[0]['follow_redirects'] is False


@pytest.mark.parametrize('case',['no_proxy','http_proxy_only','socks','empty_host','bad_port','private','mixed_private','mixed_public','empty_dns','arbitrary_host'])
def test_fake_ip_exception_cannot_allow_other_unsafe_routes(proxy_env,monkeypatch,case):
    url='https://cdn.token6688.com/original.png'
    ips=['198.18.0.114']
    if case in {'no_proxy','http_proxy_only'}: monkeypatch.delenv('HTTPS_PROXY')
    if case=='http_proxy_only': monkeypatch.setenv('HTTP_PROXY','http://127.0.0.1:7890')
    if case=='socks': monkeypatch.setenv('HTTPS_PROXY','socks5://127.0.0.1:7890')
    if case=='empty_host': monkeypatch.setenv('HTTPS_PROXY','https://')
    if case=='bad_port': monkeypatch.setenv('HTTPS_PROXY','http://localhost:invalid')
    if case=='private': ips=['10.0.0.1']
    if case=='mixed_private': ips+=['127.0.0.1']
    if case=='mixed_public': ips+=['8.8.8.8']
    if case=='empty_dns': ips=[]
    if case=='arbitrary_host': url='https://cdn.token6688.com.evil.example/original.png'
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,0,'',(ip,443)) for ip in ips])
    with pytest.raises(ProviderError) as exc: H3ImageProvider._public_url(url)
    assert exc.value.code=='UNSAFE_ARTIFACT_URL'


def test_upload_receipt_cdn_and_public_cdn_share_strict_validation(proxy_env,monkeypatch):
    assert H3ImageProvider._public_url('https://cdn.token6688.com/reference.png')=={'proxy':'http://127.0.0.1:7890','trust_env':False}
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,0,'',('8.8.8.8',443))])
    assert H3ImageProvider._public_url('https://cdn.token6688.com/reference.png')=={'trust_env':False}


def test_explicit_proxy_client_keeps_tls_verification_and_ignores_no_proxy(proxy_env):
    async def inspect_client():
        async with H3ImageProvider()._client(proxy='http://127.0.0.1:7890',trust_env=False,follow_redirects=False) as client:
            transport=client._transport_for_url(httpx.URL('https://cdn.token6688.com/image.png'))
            pool=transport._pool
            assert pool._proxy_url.host==b'127.0.0.1'
            assert pool._ssl_context.check_hostname and pool._ssl_context.verify_mode==ssl.CERT_REQUIRED
    asyncio.run(inspect_client())


def real_shape():
    evidence=Path(__file__).resolve().parents[2]/'docs/canvas-plan-20261121/evidence/image-live-first-result-shape.json'
    body=json.loads(evidence.read_text(encoding='utf-8'))['response_shape']
    body.update(status='completed',is_final=True,output_url='https://cdn.token6688.com/compressed.jpg')
    body['data']=[{'type':'image','url':body['output_url']}]
    body['result']['images'][0].update(original_url='https://cdn.token6688.com/original.png',
        url=body['output_url'],thumbnail_url='https://cdn.token6688.com/thumbnail.jpg')
    return body


def run_status(monkeypatch,body,download_fails=False):
    provider=H3ImageProvider();downloads=[]
    async def request(method,path,payload=None):
        assert method=='GET' and path=='/v1/tasks/original-job'
        return deepcopy(body),None
    async def download(url,job):
        downloads.append((url,job))
        if download_fails: raise ProviderError('Original unavailable',code='DOWNLOAD_FAILED')
        return {'url':'/media/generated/verified.png'}
    monkeypatch.setattr(provider,'_request',request)
    monkeypatch.setattr(provider,'_download_image',download)
    return provider,downloads


def test_actual_result_images_original_preferred_and_credits_never_become_cny(monkeypatch):
    provider,downloads=run_status(monkeypatch,real_shape())
    result=asyncio.run(provider.status('original-job'))
    assert downloads==[('https://cdn.token6688.com/original.png','original-job')]
    assert result['result']['_image_artifact']['original_available'] is True
    assert result['result']['actual_cost_rmb'] is None


def test_original_failure_does_not_fall_back_to_thumbnail_or_report_success(monkeypatch):
    provider,downloads=run_status(monkeypatch,real_shape(),True)
    with pytest.raises(ProviderError): asyncio.run(provider.status('original-job'))
    assert downloads==[('https://cdn.token6688.com/original.png','original-job')]


@pytest.mark.parametrize('bad_images',[[],[{},{}],{},['wrong-type']])
def test_every_provided_images_array_must_be_single_well_formed_item(monkeypatch,bad_images):
    body=real_shape();body['result']['images']=bad_images
    provider,downloads=run_status(monkeypatch,body)
    with pytest.raises(ProviderError): asyncio.run(provider.status('original-job'))
    assert not downloads


def test_without_original_download_is_not_labelled_original(monkeypatch):
    body=real_shape();body['result']['images'][0].pop('original_url')
    provider,downloads=run_status(monkeypatch,body)
    result=asyncio.run(provider.status('original-job'))
    assert downloads==[(body['output_url'],'original-job')]
    assert result['result']['_image_artifact']['original_available'] is False


@pytest.mark.parametrize('host',['cdn.token6688.com','assets.token6688.com'])
@pytest.mark.parametrize('cached,private',[(False,False),(True,False),(True,True)])
def test_prepare_upload_and_cached_reference_validate_cdn_again(proxy_env,monkeypatch,cached,private,host):
    from contextlib import contextmanager
    import hashlib
    from datetime import datetime,timezone
    import backend.app.image_generation.provider as module
    payload=b'offline reference bytes';url='https://'+host+'/sha256/ab/'+'c'*62
    transfers=[];writes=[]
    class FakeDB:
        def execute(self,query,params):
            if query.startswith('INSERT'): writes.append(params)
            return self
        def fetchone(self):
            return {'url':url,'created_at':datetime.now(timezone.utc).isoformat()} if cached else None
    @contextmanager
    def connect(): yield FakeDB()
    monkeypatch.setattr(module,'connect',connect)
    monkeypatch.setattr(module,'read_asset',lambda *a:({'media_type':'image/png'},Path('reference.png'),payload))
    if private:
        monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,0,'',('10.0.0.1',443))])
    provider=H3ImageProvider()
    async def request(method,path,**kwargs):
        transfers.append((method,path))
        assert (method,path)==('POST','/v1/files')
        return {'url':url},None
    monkeypatch.setattr(provider,'_request',request)
    parameters={'_credential_id':'fixture','_project_id':'fixture-project','_image_snapshot':{
        'references':[{'asset_id':'fixture-image','sha256':hashlib.sha256(payload).hexdigest()}]}}
    if private:
        with pytest.raises(ProviderError): asyncio.run(provider.prepare(parameters))
        assert '_image_urls' not in parameters and not transfers
    else:
        asyncio.run(provider.prepare(parameters))
        assert parameters['_image_urls']==[url]
        assert len(transfers)==len(writes)==(0 if cached else 1)


@pytest.mark.parametrize('case',['valid','public','no_proxy','private','mixed','wrong_host','http','port','credentials','path','traversal','encoded','query','fragment'])
def test_assets_reference_policy_is_separate_from_download(proxy_env,monkeypatch,case):
    url='https://assets.token6688.com/sha256/ab/'+'c'*62
    if case=='no_proxy': monkeypatch.delenv('HTTPS_PROXY')
    ips={'public':['8.8.8.8'],'private':['10.0.0.1'],'mixed':['198.18.0.114','8.8.8.8']}.get(case)
    if ips: monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,0,'',(ip,443)) for ip in ips])
    if case=='wrong_host': url=url.replace('assets.token6688.com','assets.token6688.com.evil.test')
    if case=='http': url=url.replace('https:','http:')
    if case=='port': url=url.replace('.com/', '.com:8443/')
    if case=='credentials': url=url.replace('https://','https://user@')
    if case=='path': url=url.replace('/sha256/','/other/')
    if case=='traversal': url+='/../secret'
    if case=='encoded': url=url.replace('/sha256/','/%73ha256/')
    if case=='query': url+='?redirect=https://evil.test'
    if case=='fragment': url+='#x'
    provider=H3ImageProvider()
    if case in {'valid','public'}:
        options=provider._reference_url(url)
        assert options==({'proxy':'http://127.0.0.1:7890','trust_env':False} if case=='valid' else {'trust_env':False})
    else:
        with pytest.raises(ProviderError): provider._reference_url(url)
    with pytest.raises(ProviderError): provider._public_url(url)
