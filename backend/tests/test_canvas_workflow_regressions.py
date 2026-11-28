import asyncio
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.p2.graph import build_graph
from backend.app.p2.providers import MockProvider

client = TestClient(app)

def test_invalid_storyboard_exits_without_automatically_generating_again():
    class Empty:
        mode = 'mock'
        calls = 0
        async def generate_storyboard(self, *args):
            self.calls += 1
            return {'shots': []}
    provider = Empty()
    graph = build_graph(provider, lambda *args: None)
    result = asyncio.run(graph.ainvoke({'current_node':'storyboard','brief':{},'script_text':'test',
                                      'design_result':{},'completed_nodes':[]},config={'recursion_limit':12}))
    assert provider.calls == 1
    assert result['errors'][0]['code'] == 'EMPTY_STORYBOARD'
    assert not result.get('pending_approval')

def test_approval_response_loss_can_be_replayed_without_second_decision():
    pid = client.post('/api/projects',json={'title':'Approval receipt','concept':'A synthetic regression scene'}).json()['id']
    run = client.post(f'/api/projects/{pid}/runs',json={'mode':'mock'}).json()
    body={'run_id':run['id'],**run['state']['pending_approval'],'decision':'approved'}
    first=client.post(f'/api/projects/{pid}/approvals',json=body)
    second=client.post(f'/api/projects/{pid}/approvals',json=body)
    assert first.status_code == second.status_code == 200
    assert first.json()['approval']['id']==second.json()['approval']['id']
    assert client.post(f'/api/projects/{pid}/approvals',json={**body,'decision':'rejected'}).status_code==409

def test_late_model_result_cannot_overwrite_user_saved_script(monkeypatch):
    pid=client.post('/api/projects',json={'title':'Late generation','concept':'A synthetic regression scene'}).json()['id']
    async def late(self,brief):
        response=client.put(f'/api/projects/{pid}/script',json={'script':'用户刚刚保存的正式剧本，不能被迟到结果覆盖。'})
        assert response.status_code==200
        return {'content':'LATE generated text','title':'Late'}
    monkeypatch.setattr(MockProvider,'generate_script',late)
    response=client.post(f'/api/projects/{pid}/runs',json={'mode':'mock'})
    assert response.status_code==409
    assert client.get(f'/api/projects/{pid}').json()['script']=='用户刚刚保存的正式剧本，不能被迟到结果覆盖。'
