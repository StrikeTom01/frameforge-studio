"""Ningke image runtime adapter. No task scheduling or submission retries here."""
import hashlib
import io
import ipaddress
import math
import os
import re
import socket
import warnings
from urllib.parse import urlsplit, quote

import httpx
from PIL import Image, UnidentifiedImageError
from ..p3.ningke import NingkeVideoProvider
from ..p3.providers import ProviderError, ProviderCapabilities
from ..p2.repository import connect, DATA_DIR, now
from ..p3.references import read_asset
from ..visual_assets.images import MAX_BYTES, MAX_PIXELS, MIMES
from ..visual_assets.application import digest
from .domain import MODEL_ID, ImageInput


class H3ImageProvider(NingkeVideoProvider):
    name=MODEL_ID
    capabilities=ProviderCapabilities(MODEL_ID,('image',),True,False,True,'CNY')

    def _client(self, **kwargs):
        kwargs['trust_env']=False
        return httpx.AsyncClient(**kwargs)

    async def _request(self, method, path, payload=None, files=None):
        headers=self._headers()
        if files: headers.pop('Content-Type',None)
        try:
            async with self._client(timeout=60,follow_redirects=False) as client:
                response=await client.request(method,self._base_url()+path,headers=headers,
                    **({'files':files} if files else {'json':payload}))
        except httpx.HTTPError:
            raise ProviderError('图片服务连接中断，请查询原任务',transient=True,code='IMAGE_NETWORK_ERROR') from None
        if response.status_code>=400:
            raise ProviderError(f'图片服务返回 HTTP {response.status_code}',transient=response.status_code in {429,500,502,503,504},code=f'IMAGE_HTTP_{response.status_code}')
        if len(response.content)>2*1024*1024:
            raise ProviderError('图片服务回执过大',code='IMAGE_INVALID_RESPONSE')
        try: body=response.json()
        except ValueError: raise ProviderError('图片服务回执不是JSON',code='IMAGE_INVALID_RESPONSE') from None
        if not isinstance(body,dict) or body.get('error') or body.get('code',200) not in (0,200):
            raise ProviderError('图片服务未返回有效回执',code='IMAGE_INVALID_RESPONSE')
        # Never expose raw body, headers, URLs or vendor errors in diagnostics.
        return body,None

    @staticmethod
    def params(parameters, urls=None):
        inp=ImageInput.model_validate({k:v for k,v in parameters.items() if not k.startswith('_') and k!='project_revision'})
        result=dict(prompt=inp.prompt,aspect_ratio=inp.aspect_ratio,resolution=inp.resolution,count=1,mode=inp.mode)
        if inp.references:
            if urls is None or len(urls)!=len(inp.references):
                raise ProviderError('参考传输尚未完成',code='IMAGE_REFERENCES_MISSING')
            result['images']=urls
        return result

    @classmethod
    def pricing_params(cls, parameters, urls=None):
        """Pricing names the quality tier 'size'; runtime invoke uses 'resolution'.

        Encode the same validated application intent, without changing its values
        or accepting arbitrary gateway adjustments. Never reuse this for invoke.
        """
        result=cls.params(parameters,urls)
        result['size']=result.pop('resolution')
        return result

    async def estimate(self, parameters):
        placeholders=['https://example.com/image.png']*len(parameters['references'])
        params=self.pricing_params(parameters,placeholders)
        body,_=await self._request('POST','/v1/pricing-estimate',dict(model=MODEL_ID,modality='image',params=params))
        body=body.get('data',body)
        if not isinstance(body,dict): raise ProviderError('图片报价无效',code='INVALID_QUOTE')
        values=[body.get(k) for k in ('effective_total_rmb','max_effective_total_rmb','required_freeze_rmb')]
        if any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) or x<0 for x in values):
            raise ProviderError('未取得完整人民币报价',code='INVALID_QUOTE')
        if body.get('param_adjustments'):
            raise ProviderError('网关要求调整参数，请重新选择受支持的参数',code='IMAGE_PARAMETER_ADJUSTMENT')
        billing=body.get('billing_mode','fixed_amount')
        if billing not in {'fixed_amount','token_metered'}: raise ProviderError('未知计费模式',code='INVALID_QUOTE')
        return dict(estimated_rmb=values[0],maximum_rmb=max(values),required_freeze_rmb=values[2],billing_mode=billing,currency='CNY')

    async def prepare(self, parameters):
        """Before dispatching: uploads do not submit inference orders."""
        urls=[]
        for ref in parameters['_image_snapshot']['references']:
            key=digest([parameters['_credential_id'],parameters['_project_id'],ref['asset_id'],ref['sha256']])
            asset,path,data=read_asset(parameters['_project_id'],ref['asset_id'],'image')
            if hashlib.sha256(data).hexdigest()!=ref['sha256']:
                raise ProviderError('参考图片已变化',code='IMAGE_REFERENCE_CHANGED')
            with connect() as db: cached=db.execute('SELECT * FROM image_transfers WHERE cache_key=?',(key,)).fetchone()
            # Use a short transport cache; signed upstream URLs have no guaranteed lifetime.
            from datetime import datetime, timezone
            if cached and (datetime.now(timezone.utc)-datetime.fromisoformat(cached['created_at'])).total_seconds()<240:
                self._reference_url(cached['url'])
                urls.append(cached['url']); continue
            body,_=await self._request('POST','/v1/files',files={'file':('reference'+path.suffix,data,asset['media_type'])})
            item=body.get('data',body); url=item.get('url') if isinstance(item,dict) else None
            if not isinstance(url,str): raise ProviderError('参考上传未返回可用地址',code='IMAGE_UPLOAD_INVALID')
            self._reference_url(url)
            with connect() as db:
                db.execute('INSERT OR REPLACE INTO image_transfers VALUES(?,?,?)',(key,url,now()))
            urls.append(url)
        parameters['_image_urls']=urls  # private, in-memory transport only

    async def submit(self, kind, parameters, idempotency_key, attempt):
        if kind!='image': raise ProviderError('图像适配器不接受视频',code='IMAGE_KIND_MISMATCH')
        payload=dict(model_id=MODEL_ID,modality='image',operation='generate',
            params=self.params(parameters,parameters.get('_image_urls',[])),
            client_request_id=hashlib.sha256(idempotency_key.encode()).hexdigest())
        body,_=await self._request('POST','/api/v1/model-runtime/invoke',payload)
        job=body.get('task_id')
        if not isinstance(job,str) or not job or len(job)>256:
            raise ProviderError('图片受理回执缺少任务号，请核对原订单',code='IMAGE_RECEIPT_MISSING')
        return dict(status='submitted',provider_job_id=job,result={'outputs':[],'actual_cost_rmb':None})

    async def status(self, provider_job_id):
        try: body,_=await self._request('GET','/v1/tasks/'+quote(provider_job_id,safe=''))
        except ProviderError as error:
            if error.code=='IMAGE_HTTP_404':
                raise ProviderError('原任务暂时查不到，保留原订单等待核对',transient=True,code='IMAGE_JOB_NOT_FOUND') from None
            raise
        base=dict(status='submitted',provider_job_id=provider_job_id)
        if body.get('is_final') is not True: return base
        if body.get('status')=='failed':
            return dict(**{**base,'status':'failed'},error_code='REMOTE_GENERATION_FAILED',message='远端图片任务失败；未创建新订单')
        if body.get('status')!='completed':
            raise ProviderError('图片终态不明确，保留原任务',transient=True,code='IMAGE_RESULT_MISSING')
        data=body.get('result',{})
        if data is None: data={}
        if not isinstance(data,dict): raise ProviderError('图片结果格式无效',code='IMAGE_RESULT_MISSING')
        items=[]
        # The live gateway exposes originals in result.images, and compressed
        # aliases in root data/output_url. Validate every supplied collection.
        for collection in (data.get('images'),body.get('data'),data.get('data')):
            if collection is None: continue
            if not isinstance(collection,list) or len(collection)!=1:
                raise ProviderError('单张图片订单返回数量不符',code='IMAGE_RESULT_COUNT')
            if not isinstance(collection[0],dict):
                raise ProviderError('图片结果格式无效',code='IMAGE_RESULT_MISSING')
            items.append(collection[0])
        original=next((item['original_url'] for item in items if item.get('original_url')),None) or body.get('original_url')
        url=original or body.get('output_url') or next((item['url'] for item in items if item.get('url')),None)
        if not url: raise ProviderError('图片完成但地址缺失',transient=True,code='IMAGE_RESULT_MISSING')
        artifact=await self._download_image(url,provider_job_id)
        artifact['original_available']=bool(original)
        return dict(**{**base,'status':'completed'},result={'_image_artifact':artifact,'actual_cost_rmb':None})

    @staticmethod
    def _public_url(url):
        return H3ImageProvider._validated_url(url, reference=False)

    def _reference_url(self, url):
        # Upload storage is a separate trust boundary; it is never a download CDN.
        try: host=urlsplit(url).hostname if isinstance(url,str) else None
        except ValueError: host=None
        if host=='assets.token6688.com':
            return self._validated_url(url, reference=True)
        return self._public_url(url)  # Keep existing validated CDN upload receipts.

    @staticmethod
    def _validated_url(url, *, reference):
        try:
            if not isinstance(url,str) or len(url)>8192: raise ValueError('invalid URL')
            if any(ord(c)<=32 or ord(c)==127 for c in url) or '\\' in url: raise ValueError('invalid URL')
            parsed=urlsplit(url)
            host='assets.token6688.com' if reference else 'cdn.token6688.com'
            valid=parsed.scheme=='https' and parsed.hostname==host and parsed.username is None and parsed.password is None and parsed.port in (None,443)
            if reference:
                valid=valid and not parsed.query and not parsed.fragment and bool(re.fullmatch(r'/sha256/[0-9a-f]{2}/[0-9a-f]{62}(?:\.(?:png|jpg|jpeg|webp))?',parsed.path))
        except ValueError:
            valid=False
        # Separate exact upload/download hosts. No redirects or arbitrary paths.
        if not valid:
            raise ProviderError('图片地址不是受信任的公网HTTPS CDN',code='UNSAFE_ARTIFACT_URL')
        try: addresses=socket.getaddrinfo(parsed.hostname,443,type=socket.SOCK_STREAM)
        except OSError: raise ProviderError('图片地址解析失败',transient=True,code='DOWNLOAD_DNS_ERROR') from None
        ips={ipaddress.ip_address(x[4][0]) for x in addresses}
        proxy=os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy')
        try:
            proxy_url=urlsplit(proxy) if proxy else None
            valid_proxy=bool(proxy_url and proxy_url.scheme in {'http','https'} and proxy_url.hostname
                and proxy_url.port!=0 and proxy_url.path in ('','/') and not proxy_url.query and not proxy_url.fragment)
        except ValueError:
            valid_proxy=False
        # Match the existing P3 video's bounded fake-IP policy: only this exact
        # allowed host, ALL answers in the fake range, and an explicit trusted proxy.
        # Keep the HTTPS hostname as the CONNECT destination and TLS identity;
        # never connect directly to fake/private IPs, and never honor NO_PROXY.
        fake_cdn=bool(valid_proxy and ips and all(ip.version==4 and ip in ipaddress.ip_network('198.18.0.0/15') for ip in ips))
        if not ips or (any(not ip.is_global for ip in ips) and not fake_cdn):
            raise ProviderError('图片地址解析到非公网网络',code='UNSAFE_ARTIFACT_URL')
        return {'proxy':proxy,'trust_env':False} if fake_cdn else {'trust_env':False}

    async def _download_image(self, url, job):
        transport_options=self._public_url(url) or {}
        data=bytearray()
        try:
            async with self._client(timeout=120,follow_redirects=False,**transport_options) as client:
                async with client.stream('GET',url) as response:
                    if response.status_code!=200: raise ProviderError('图片下载未返回文件',transient=True,code='DOWNLOAD_FAILED')
                    async for chunk in response.aiter_bytes():
                        if len(data)+len(chunk)>MAX_BYTES: raise ProviderError('图片超过15MiB',code='ARTIFACT_TOO_LARGE')
                        data.extend(chunk)
        except httpx.HTTPError: raise ProviderError('图片下载中断',transient=True,code='DOWNLOAD_FAILED') from None
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error',Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as im:
                    width,height=im.size; fmt=im.format
                    if fmt not in MIMES or getattr(im,'n_frames',1)!=1 or min(width,height)<16 or max(width,height)>8192 or width*height>MAX_PIXELS: raise ValueError('invalid image')
                    im.verify()
                with Image.open(io.BytesIO(data)) as im: im.load()
        except (ValueError,OSError,UnidentifiedImageError,Image.DecompressionBombError,Image.DecompressionBombWarning):
            raise ProviderError('返回图片无法完整解码或尺寸不符',code='ARTIFACT_INVALID') from None
        sha=hashlib.sha256(data).hexdigest(); ext={'PNG':'png','JPEG':'jpg','WEBP':'webp'}[fmt]
        filename='h3-image-'+hashlib.sha256(job.encode()).hexdigest()[:24]+'-'+sha[:24]+'.'+ext
        directory=DATA_DIR/'media'/'generated'; directory.mkdir(parents=True,exist_ok=True)
        from uuid import uuid4
        temp=directory/(filename+'.'+uuid4().hex+'.part')
        try: temp.write_bytes(data); temp.replace(directory/filename)
        except OSError: raise ProviderError('图片无法保存到本地',transient=True,code='DOWNLOAD_FAILED') from None
        finally: temp.unlink(missing_ok=True)
        return dict(url='/media/generated/'+filename,filename=filename,sha256=sha,width=width,height=height,media_type=MIMES[fmt],byte_size=len(data))
