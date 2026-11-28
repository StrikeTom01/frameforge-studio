"""Disposable real app; only external image HTTP transport is a labelled fixture."""
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='frameforge-image-browser-qa-') as folder:
        os.environ.update(FRAMEFORGE_DATA=folder,FRAMEFORGE_CONFIG_FILE=str(Path(folder)/'absent.env'),FRAMEFORGE_FRONTEND_DIST=str(ROOT/'frontend'/'dist-qa'),
                          FRAMEFORGE_MINIMAX_API_KEY='offline-fixture-only',FRAMEFORGE_LLM_API_KEY='',
                          LANGSMITH_TRACING='false',LANGCHAIN_TRACING_V2='false')
        blocked=[]
        import httpx
        from PIL import Image,ImageDraw
        def deny(*args,**kwargs):
            blocked.append('unexpected external transport')
            raise RuntimeError('External network forbidden in image QA')
        async def deny_async(*args,**kwargs):deny()
        httpx.HTTPTransport.handle_request=deny
        httpx.AsyncHTTPTransport.handle_async_request=deny_async
        real_connect=socket.socket.connect
        def connect(sock,address):
            if sock.family in (socket.AF_INET,socket.AF_INET6) and address[0] not in {'127.0.0.1','::1'}:deny()
            return real_connect(sock,address)
        socket.socket.connect=connect
        real_dns=socket.getaddrinfo
        def dns(host,*args,**kwargs):
            if host=='cdn.token6688.com':return [(socket.AF_INET,socket.SOCK_STREAM,6,'',('8.8.8.8',443))]
            if host not in {'127.0.0.1','localhost','::1',None}:deny()
            return real_dns(host,*args,**kwargs)
        socket.getaddrinfo=dns
        from backend.app.main import app,DATA_DIR
        from backend.app.image_generation.provider import H3ImageProvider
        from backend.app.p3.ningke import NingkeVideoProvider
        async def external_catalog(self,method,path,payload=None):
            if method=='GET' and path=='/v1/skills/models?type=chat':return {'models':[]},None
            deny()
        NingkeVideoProvider._request=external_catalog
        assert DATA_DIR.resolve()==Path(folder).resolve()
        events=[];jobs={};uploads=[]
        def handler(req):
            payload=json.loads(req.content) if req.content and req.headers.get('content-type','').startswith('application/json') else None
            path=req.url.path
            if path=='/v1/pricing-estimate':
                return httpx.Response(200,json={'effective_total_rmb':0,'max_effective_total_rmb':0,'required_freeze_rmb':0,'billing_mode':'fixed_amount'})
            if path=='/v1/files':
                uploads.append(len(req.content));events.append({'type':'upload','bytes':len(req.content)})
                return httpx.Response(201,json={'url':f'https://cdn.token6688.com/reference-{len(uploads)}.png'})
            if path=='/api/v1/model-runtime/invoke':
                ident='fixture-image-'+str(len(jobs)+1);jobs[ident]=payload
                events.append({'type':'submit','job_id':ident,'payload':payload})
                if 'SIMULATE_RECEIPT_LOSS' in payload['params']['prompt']:
                    raise httpx.ReadTimeout('Synthetic accepted order with lost receipt')
                return httpx.Response(200,json={'task_id':ident,'status':'pending'})
            if path.startswith('/v1/tasks/'):
                job=path.rsplit('/',1)[1];assert job in jobs
                return httpx.Response(200,json={'status':'completed','is_final':True,'output_url':f'https://cdn.token6688.com/{job}.png'})
            if path.startswith('/fixture-image-'):
                number=int(path.rsplit('-',1)[1].split('.')[0]);im=Image.new('RGB',(512,512),(30+number*20,80,130))
                draw=ImageDraw.Draw(im);draw.rectangle((130,100,380,430),outline='white',width=12)
                draw.text((30,30),'OFFLINE QA FIXTURE - NOT AI',fill='white')
                buf=io.BytesIO();im.save(buf,'PNG')
                return httpx.Response(200,content=buf.getvalue(),headers={'content-type':'image/png'})
            raise AssertionError('Unexpected fixture route '+path)
        transport=httpx.MockTransport(handler)
        H3ImageProvider._client=lambda self,**kwargs:httpx.AsyncClient(transport=transport,**kwargs)
        @app.get('/api/qa-isolation')
        def isolation():return {'suite':'image-c11','temporary_data':True,'external_network':False}
        @app.get('/api/qa-events')
        def evidence():return {'events':events,'orders':len(jobs),'uploads':len(uploads),'blocked':blocked}
        import uvicorn
        uvicorn.run(app,host='127.0.0.1',port=8793,log_level='warning')
