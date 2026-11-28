"""Real business API + explicitly synthetic external adapter, on disposable storage."""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='frameforge-vertical-fixture-') as directory:
        os.environ.update(FRAMEFORGE_DATA=directory,FRAMEFORGE_CONFIG_FILE=str(Path(directory)/'absent.env'),FRAMEFORGE_FRONTEND_DIST=str(ROOT/'frontend'/'dist-qa'),
                          FRAMEFORGE_MINIMAX_API_KEY='offline-vertical-fixture',FRAMEFORGE_LLM_API_KEY='',
                          LANGSMITH_TRACING='false',LANGCHAIN_TRACING_V2='false')
        import httpx
        def deny(*args,**kwargs):raise RuntimeError('External network forbidden in vertical fixture')
        async def deny_async(*args,**kwargs):deny()
        httpx.HTTPTransport.handle_request=deny
        httpx.AsyncHTTPTransport.handle_async_request=deny_async
        original_connect=socket.socket.connect
        def connect(sock,address):
            if sock.family in (socket.AF_INET,socket.AF_INET6) and address[0] not in {'127.0.0.1','::1'}:deny()
            return original_connect(sock,address)
        socket.socket.connect=connect
        from backend.app.main import app,DATA_DIR
        from backend.app.p3 import api,service
        from backend.app.p3.ningke import normalize
        from backend.app.p3.references import wire_references
        from backend.app.assist import catalog
        import imageio_ffmpeg
        assert DATA_DIR.resolve()==Path(directory).resolve()
        output=DATA_DIR/'media'/'generated'/'OFFLINE_FIXTURE_NOT_AI.mp4'
        output.parent.mkdir(parents=True,exist_ok=True)
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-f','lavfi','-i',
                        'testsrc2=size=256x256:rate=12:duration=4','-an','-c:v','libx264',
                        '-pix_fmt','yuv420p','-movflags','+faststart',str(output)],check=True,timeout=20)
        events=[]
        class FakeVideo:
            name='minimax-h3'
            capabilities=api.MiniMaxVideoProvider().capabilities
            async def estimate(self,parameters):
                # All production input normalization and owned-reference validation run.
                p=normalize(parameters);wire_references(parameters,p['params'],estimate=True)
                events.append({'type':'estimate'})
                return {'estimated_rmb':0,'maximum_rmb':0,'currency':'CNY'}
            async def submit(self,kind,parameters,key,attempt):
                p=normalize(parameters);wire=wire_references(parameters,p['params'])
                hashes=[hashlib.sha256(base64.b64decode(url.split(',',1)[1])).hexdigest() for url in wire.get('images',[])]
                job='fixture-'+hashlib.sha256(key.encode()).hexdigest()[:16]
                events.append({'type':'submit','job_id':job,'key':key,'attempt':attempt,'reference_hashes':hashes,
                               'binding_digest':parameters.get('_visual_binding',{}).get('digest')})
                return {'status':'submitted','provider_job_id':job}
            async def status(self,job):
                events.append({'type':'status','job_id':job})
                return {'status':'completed','provider_job_id':job,'result':{
                    'artifact_url':'/media/generated/'+output.name,'artifact_filename':output.name,
                    'media_type':'video/mp4','label':'OFFLINE FIXTURE — NOT AI','duration_sec':4}}
        fake=FakeVideo();original_provider=service.provider_for
        service.provider_for=lambda mode:fake if mode=='real' else original_provider(mode)
        api.MiniMaxVideoProvider=lambda:fake
        async def models(refresh=False):return {'models':[catalog.LOCAL],'default_model_id':catalog.LOCAL['id']}
        catalog.models=models
        @app.get('/api/qa-isolation')
        def isolation():return {'suite':'canvas-vertical','temporary_data':True,'external_network':False,'provider':'FIXTURE_NOT_AI'}
        @app.get('/api/qa-events')
        def evidence():return {'events':events,'artifact_sha256':hashlib.sha256(output.read_bytes()).hexdigest()}
        import uvicorn
        uvicorn.run(app,host='127.0.0.1',port=8792,log_level='warning')
