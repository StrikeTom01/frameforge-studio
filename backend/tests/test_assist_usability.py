"""Focused usability reproductions, not browser acceptance.

Temporary DB and deny_network come from conftest. Store tests execute the real
TypeScript store in Node with an in-memory API and localStorage; no browser,
model, personal data, or live service is used. Tests named `reproduces` document
observed endpoint sequences; their passing does NOT mean that UX is correct.
"""
import json
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import asyncio
import httpx
import pytest
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.assist import catalog
from backend.app.p3.ningke import NingkeVideoProvider


client = TestClient(app)
TEXT = '山间清晨的湖泊薄雾流动，镜头缓慢前推，阳光穿过树林。'
ROOT = Path(__file__).resolve().parents[2]


def project():
    result = client.post('/api/projects', json={'title': 'Usability isolated project', 'concept': TEXT})
    assert result.status_code == 201, result.text
    pid = result.json()['id']
    result = client.put(f'/api/projects/{pid}/script', json={'script': TEXT})
    assert result.status_code == 200, result.text
    return result.json()


def draft(p, purpose):
    result = client.post('/api/assist/drafts', json={'model_id': 'local-mock', 'purpose': purpose,
        'input': TEXT, 'project_id': p['id'], 'request_id': str(uuid4()), 'confirm_usage': False})
    assert result.status_code == 200, result.text
    assert result.json()['status'] == 'completed'
    return result.json()


def test_reproduces_generate_then_approve_instruction_makes_storyboard_unusable():
    """AssistantPanel permits generation and tells user to approve then adopt.

    App's storyboard input is project.script, so approving the unchanged script
    still invalidates the draft solely through the revision increment.
    """
    p = project()
    board = draft(p, 'storyboard')
    approved = client.post(f'/api/projects/{p["id"]}/script/approve')
    assert approved.status_code == 200, approved.text
    current = approved.json()
    assert current['script'] == p['script']
    assert current['revision'] == p['revision'] + 1
    adopted = client.post(f'/api/assist/drafts/{board["id"]}/apply',
        json={'expected_revision': current['revision'], 'content': board['content']})
    assert adopted.status_code == 409, adopted.text
    assert client.get(f'/api/assist/drafts/{board["id"]}').json()['applied_at'] is None


def test_reproduces_successful_apply_without_frontend_sync_blocks_next_save():
    """If AssistantPanel signature changes while awaiting apply, onApplied is skipped.

    Backend success + retained frontend revision then produces exactly this 409.
    React interaction itself is a code-review finding, not a browser assertion.
    """
    p = project()
    item = draft(p, 'character')
    result = client.post(f'/api/assist/drafts/{item["id"]}/apply',
        json={'expected_revision': p['revision'], 'content': item['content']})
    assert result.status_code == 200, result.text
    assert result.json()['revision'] == p['revision'] + 1
    stale_save = client.put(f'/api/projects/{p["id"]}/creative-documents/scene',
        json={'expected_revision': p['revision'], 'content': '用户的场景修改'})
    assert stale_save.status_code == 409, stale_save.text
    assert client.get(f'/api/assist/drafts/{item["id"]}').json()['applied_at'] is not None


def test_reproduces_second_sibling_draft_blocked_after_first_is_applied():
    p = project()
    character, scene = draft(p, 'character'), draft(p, 'scene')
    first = client.post(f'/api/assist/drafts/{character["id"]}/apply',
        json={'expected_revision': p['revision'], 'content': character['content']})
    assert first.status_code == 200, first.text
    second = client.post(f'/api/assist/drafts/{scene["id"]}/apply',
        json={'expected_revision': first.json()['revision'], 'content': scene['content']})
    assert second.status_code == 409, second.text
    assert client.get(f'/api/assist/drafts/{scene["id"]}').json()['applied_at'] is None


STORE_HARNESS = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const {createRequire} = require('node:module');
const frontend = path.join(process.cwd(), 'frontend');
const fromFrontend = createRequire(path.join(frontend, 'package.json'));
const ts = fromFrontend('typescript');
const source = fs.readFileSync(path.join(frontend, 'src/state/store.ts'), 'utf8');
const code = ts.transpileModule(source, {compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
}}).outputText;
const stored = new Map();
const api = {listProjects: async () => [], listRuns: async () => ({runs:[]}),
  getProject: async id => ({id, revision:1, status:'draft', script:'', shots:[], assets:[]})};
const moduleObject = {exports:{}};
const sandbox = {module:moduleObject,exports:moduleObject.exports,
  require:id => id === '../api/client' ? {api} : fromFrontend(id),
  localStorage:{getItem:key => stored.get(key) || null,setItem:(key,value) => stored.set(key,value)},
  console};
vm.runInNewContext(code, sandbox, {filename:'actual-store.transpiled.cjs'});
const store = moduleObject.exports.useStudioStore;
(async () => {
  if(process.argv[1] === 'late-save') {
    await store.getState().openProject('A','script');
    const responseFromPriorSave = {...store.getState().project,revision:2};
    await store.getState().openProject('B','script');
    store.getState().setDraftScript('UNSAVED B SCRIPT');
    // App ScriptEditor.save/import and ShotModal.submit call syncProject
    // unconditionally when the old HTTP response finally arrives.
    await store.getState().syncProject(responseFromPriorSave);
  } else {
    let finishA;
    api.getProject = id => id === 'A' ? new Promise(resolve => {finishA=resolve;}) :
      Promise.resolve({id,revision:1,status:'draft',script:'',shots:[],assets:[]});
    const oldClick = store.getState().openProject('A','script');
    await store.getState().openProject('B','storyboard');
    finishA({id:'A',revision:1,status:'draft',script:'',shots:[],assets:[]});
    await oldClick;
  }
  console.log(JSON.stringify({project_id:store.getState().project.id,
    tab:store.getState().tab, draftScript:store.getState().draftScript}));
})().catch(error => {console.error(error);process.exitCode=1;});
"""


def run_store(scenario):
    node = shutil.which('node')
    assert node, 'Node required to execute real Zustand store (no browser)'
    result = subprocess.run([node, '-e', STORE_HARNESS, scenario], cwd=ROOT,
        capture_output=True, text=True, encoding='utf-8', timeout=20)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_late_save_response_must_not_replace_current_project_with_previous_one():
    result = run_store('late-save')
    assert result['project_id'] == 'B', result
    assert result['draftScript'] == 'UNSAVED B SCRIPT', result


def test_latest_project_selection_must_win_over_older_slow_request():
    result = run_store('out-of-order-open')
    assert result['project_id'] == 'B', result
    assert result['tab'] == 'storyboard', result


@pytest.fixture
def reasoning_gateway(monkeypatch, offline_boundary):
    """Exercise actual HTTP adapter and timeout config with a local transport."""
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'qa-reasoning-only-fake-secret')
    catalog._cache.clear()
    monkeypatch.setattr(catalog, '_lock', asyncio.Lock())
    state = {'requests': [], 'finish': 'stop', 'message': {'content': TEXT}, 'timeout': False}

    def handle(request):
        state['requests'].append(request)
        if request.method == 'GET':
            return httpx.Response(200, json={'models': [{'name': 'minimax-m3', 'type': 'chat',
                'display_name': 'Synthetic M3', 'api_format': 'openai', 'api_endpoint': '/v1/chat/completions'}]})
        assert request.url.path == '/v1/chat/completions'
        if state['timeout']:
            raise httpx.ReadTimeout('simulated inference timeout', request=request)
        return httpx.Response(200, json={'choices': [{'finish_reason': state['finish'], 'message': state['message']}],
            'usage': {'completion_tokens': 2000, 'completion_tokens_details': {'reasoning_tokens': 1999}}})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(handle)))
    yield state
    catalog._cache.clear()


def real_body(p, purpose='scene'):
    return {'model_id': 'minimax-m3', 'purpose': purpose, 'input': TEXT, 'project_id': p['id'],
            'request_id': str(uuid4()), 'confirm_usage': True}


def assert_failed_unapplied_no_retry(p, body, expected_code):
    response = client.post('/api/assist/drafts', json=body)
    assert response.status_code == 200, response.text
    item = response.json()
    assert item['status'] == 'failed' and item['content'] == '' and item['applied_at'] is None
    assert item['data']['failure_code'] == expected_code
    assert item['error']
    assert client.get(f'/api/projects/{p["id"]}').json() == p
    assert client.post(f'/api/assist/drafts/{item["id"]}/apply',
        json={'expected_revision': p['revision']}).status_code == 409
    assert client.post('/api/assist/drafts', json=body).json()['id'] == item['id']
    assert client.get(f'/api/assist/requests/{body["request_id"]}').json()['status'] == 'failed'
    return item


@pytest.mark.parametrize('content', ['', 'partial final text'])
def test_reasoning_exhausted_length_is_explicit_failed_never_adopted(reasoning_gateway, content):
    reasoning_gateway.update(finish='length', message={'content': content, 'reasoning_content': 'SYNTHETIC_PRIVATE_REASONING'})
    p = project()
    item = assert_failed_unapplied_no_retry(p, real_body(p), 'ASSIST_OUTPUT_TRUNCATED')
    assert 'SYNTHETIC_PRIVATE_REASONING' not in json.dumps(item)
    assert len([r for r in reasoning_gateway['requests'] if r.method == 'POST']) == 1


@pytest.mark.parametrize('message', [{'reasoning_content': 'ONLY_REASONING'},
    {'content': '', 'reasoning_content': 'ONLY_REASONING'}, {'content': None, 'reasoning_content': 'ONLY_REASONING'}])
def test_reasoning_only_is_never_promoted_to_final_content(reasoning_gateway, message):
    reasoning_gateway['message'] = message
    p = project()
    item = assert_failed_unapplied_no_retry(p, real_body(p), 'INVALID_ASSIST_OUTPUT')
    assert 'ONLY_REASONING' not in json.dumps(item)
    assert len([r for r in reasoning_gateway['requests'] if r.method == 'POST']) == 1


@pytest.mark.parametrize('purpose,expected_tokens', [('idea', 8000), ('prompt', 8000), ('character', 8000),
    ('scene', 8000), ('script', 12000), ('storyboard', 12000)])
def test_six_purposes_send_reasoning_budget_and_180_second_text_timeout(reasoning_gateway, purpose, expected_tokens):
    if purpose == 'storyboard':
        reasoning_gateway['message'] = {'content': json.dumps({'shots': [{'title': '湖泊', 'prompt': TEXT, 'duration_sec': 4}]})}
    p = project()
    response = client.post('/api/assist/drafts', json=real_body(p, purpose))
    assert response.status_code == 200 and response.json()['status'] == 'completed', response.text
    requests = reasoning_gateway['requests']
    post = next(r for r in requests if r.method == 'POST')
    assert json.loads(post.content)['max_tokens'] == expected_tokens
    assert post.extensions['timeout']['read'] == 180
    assert next(r for r in requests if r.method == 'GET').extensions['timeout']['read'] == 60
    # The class default is still 60 for a separate video provider instance.
    asyncio.run(NingkeVideoProvider()._request('GET', '/v1/skills/models?type=chat'))
    assert requests[-1].extensions['timeout']['read'] == 60


def test_text_timeout_is_failed_persistent_and_never_automatically_retried(reasoning_gateway):
    reasoning_gateway['timeout'] = True
    p = project()
    assert_failed_unapplied_no_retry(p, real_body(p), 'NINGKE_NETWORK_ERROR')
    posts = [r for r in reasoning_gateway['requests'] if r.method == 'POST']
    assert len(posts) == 1 and posts[0].extensions['timeout']['read'] == 180


PANEL_HARNESS = r"""
// Execute the actual component logic with deterministic hooks. This checks
// callbacks/effects and rendered button props, NOT DOM/browser acceptance.
const fs=require('node:fs'), vm=require('node:vm'), path=require('node:path');
const fromFrontend=require('node:module').createRequire(path.join(process.cwd(),'frontend/package.json'));
const ts=fromFrontend('typescript');
const code=ts.transpileModule(fs.readFileSync('frontend/src/components/AssistantPanel.tsx','utf8'),{
 compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}
}).outputText;
const values=[], effects=[], pendingEffects=[]; let index=0, effectIndex=0;
const react={
 useState(initial){const n=index++;if(!(n in values))values[n]=typeof initial==='function'?initial():initial;
   return [values[n],value=>{values[n]=typeof value==='function'?value(values[n]):value;}];},
 useRef(initial){const n=index++;if(!(n in values))values[n]={current:initial};return values[n];},
 useEffect(fn,deps){const n=effectIndex++,previous=effects[n];
   if(!previous||!deps||deps.some((d,i)=>!Object.is(d,previous.deps[i]))){
     effects[n]={deps,cleanup:previous?.cleanup};pendingEffects.push(()=>{effects[n].cleanup?.();effects[n].cleanup=fn();});}}
};
const p={id:'qa-panel-project',revision:7,status:'script_review',script:'same saved script',concept:'same brief'};
const props={purpose:'script',input:p.script,context:p.concept,project:p};
const row={id:'qa-panel-draft',request_id:'qa-request-id',project_id:p.id,project_revision:7,
 purpose:'script',model_id:'qa-text',status:'completed',content:'Generated editable script content',data:{},applied_at:null};
const saved=new Map();let postCount=0,applyCount=0,finishApply,interval;
const api={assistModels:async()=>({models:[{id:'qa-text',name:'QA',enabled:true,external:true,purposes:['script'],billing:'tokens'}],default_model_id:'qa-text'}),
 assistDrafts:async()=>({drafts:[]}),assistByRequest:async()=>row,
 assistCreate:async()=>{postCount++;return row;},
 assistApply:()=>new Promise(resolve=>{finishApply=resolve;})};
props.onApplied=async()=>{applyCount++;};
const moduleObject={exports:{}};
const sandbox={module:moduleObject,exports:moduleObject.exports,
 require:id=>id==='react'?react:id==='../api/client'?{api,HttpError:class extends Error{}}:fromFrontend(id),
 localStorage:{getItem:k=>saved.get(k)||null,setItem:(k,v)=>saved.set(k,v),removeItem:k=>saved.delete(k)},
 window:{setInterval:fn=>{interval=fn;return 1;},clearInterval:()=>{interval=null;}},
 crypto:{randomUUID:()=>row.request_id},console};
if(process.argv[1]==='reload-pending'){
 const origin=JSON.stringify([p.id,7,'script',p.script,p.concept,'保持原有主角']);
 saved.set('frameforge:assist:pending:'+p.id+':script',JSON.stringify({origin,body:{model_id:'qa-text',purpose:'script',input:p.script,instruction:'保持原有主角',project_id:p.id,request_id:row.request_id,confirm_usage:true}}));
}
vm.runInNewContext(code,sandbox,{filename:'actual-AssistantPanel.transpiled.cjs'});
let tree;
function render(){index=0;effectIndex=0;tree=moduleObject.exports.AssistantPanel(props);while(pendingEffects.length)pendingEffects.shift()();return tree;}
function nodes(value){if(!value)return[];if(Array.isArray(value))return value.flatMap(nodes);
 if(typeof value==='object'&&value.props)return[value,...nodes(value.props.children)];return[];}
function button(label){const found=nodes(tree).find(x=>x.type==='button'&&x.props.children===label);if(!found)throw Error('Missing button '+label);return found;}
const flush=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 render();await flush();render();await flush();render();
 if(process.argv[1]==='reload-pending'){
   if(!interval)throw Error('Pending request has no recovery timer');
   interval();await flush();render();
   const adopt=button('采用并保存新版本');
   const requirements=nodes(tree).find(x=>x.props['aria-label']==='生成要求');
   console.log(JSON.stringify({disabled:adopt.props.disabled,postCount,instruction:requirements.props.value}));
 }else{
   button('智能生成').props.onClick();await flush();render();
   button('采用并保存新版本').props.onClick();render();
   const requirements=nodes(tree).find(x=>x.props['aria-label']==='生成要求');
   requirements.props.onChange({target:{value:'新的输入要求'}});render();
   finishApply({...p,revision:8,script:row.content});await flush();render();
   console.log(JSON.stringify({applyCallbackCount:applyCount,postCount}));
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
"""


def run_panel(scenario):
    result = subprocess.run([shutil.which('node'), '-e', PANEL_HARNESS, scenario], cwd=ROOT,
        capture_output=True, text=True, encoding='utf-8', timeout=20)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_successful_apply_must_sync_project_even_if_requirements_edited_inflight():
    result = run_panel('edit-during-apply')
    assert result['applyCallbackCount'] == 1, result


def test_recovered_pending_draft_with_unchanged_project_must_be_adoptable():
    result = run_panel('reload-pending')
    assert result['postCount'] == 0, result
    assert result['disabled'] is False, result
