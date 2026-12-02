"""Read-only recovery must work without a provider or a still-valid quote."""
import json
from uuid import uuid4
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.p2.repository import connect, now
from backend.app.p3.repository import stable_key

client = TestClient(app)


def create():
    request_id = str(uuid4())
    body = dict(concept='A blue robot watches the sunrise by a quiet lake.',
                duration_sec=4, aspect_ratio='16:9', confirm_content=True, request_id=request_id)
    return request_id, client.post('/api/quick-projects', json=body).json()


def test_quick_project_receipt_survives_response_loss_and_cannot_create():
    rid, project = create()
    before = len(client.get('/api/projects').json())
    result = client.get('/api/quick-projects/requests/' + rid)
    assert result.status_code == 200
    assert result.json()['id'] == project['id']
    assert client.get('/api/quick-projects/requests/missing-receipt').status_code == 404
    assert len(client.get('/api/projects').json()) == before


def test_order_receipt_is_project_scoped_and_does_not_need_current_quote_or_credentials():
    _, project = create()
    _, other = create()
    quote_id, task_id = str(uuid4()), str(uuid4())
    key = stable_key(project['id'], 'video', None, 'real', {'quote_id': quote_id})
    with connect() as db:
        db.execute('''INSERT INTO generation_tasks
          (id,project_id,kind,mode,provider,idempotency_key,status,parameters_json,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?)''', (task_id,project['id'],'video','real','minimax-h3',key,
          'reconciliation_required',json.dumps({'prompt':'safe','_credential_id':'do-not-expose'}),now(),now()))
        db.execute("UPDATE projects SET status='draft' WHERE id=?", (project['id'],))
    result = client.get(f'/api/projects/{project["id"]}/generation-orders/{quote_id}')
    assert result.status_code == 200
    assert result.json()['id'] == task_id
    assert result.json()['status'] == 'reconciliation_required'
    assert '_credential_id' not in result.json()['parameters']
    assert client.get(f'/api/projects/{other["id"]}/generation-orders/{quote_id}').status_code == 404
    assert client.get(f'/api/projects/{project["id"]}/generation-orders/unknown').status_code == 404


def test_h3_capabilities_describe_supported_home_defaults():
    providers = client.get('/api/providers/capabilities').json()['providers']
    model = next(item for item in providers if item['name'] == 'minimax-h3')
    assert model['defaults'] == {'duration_sec':4,'resolution':'768p','aspect_ratio':'16:9','mode':'text-to-video'}
    assert model['defaults']['resolution'] in model['resolutions']
    assert 'reference' in model['modes'] and '9:16' in model['aspect_ratios']
