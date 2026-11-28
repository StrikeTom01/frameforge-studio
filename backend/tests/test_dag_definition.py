"""C12 contracts: disposable offline DB; no executor or provider calls."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.p2.repository import connect

client = TestClient(app)


def project():
    result = client.post('/api/projects', json={'title': 'DAG test', 'concept': 'Offline graph contract'})
    assert result.status_code == 201, result.text
    return result.json()


def base(p):
    return f'/api/projects/{p["id"]}/canvases/custom'


def node(ident, kind='brief', **config):
    return dict(id=ident, type=kind, type_version=1, config=config, position=dict(x=10, y=20))


def edge(ident, source, target, source_port='brief', target_port='brief', order=0):
    return dict(id=ident, source=source, target=target, source_port=source_port, target_port=target_port, order=order)


def graph(nodes=None, edges=None, **extra):
    return dict(schema_version=1, nodes=nodes or [], edges=edges or [], **extra)


def save(p, g, revision=0):
    return client.put(base(p) + '/definition', json=dict(g, expected_revision=revision))


def validate(p, g, **extra):
    return client.post(base(p) + '/validate', json=dict(g, **extra))


def codes(response):
    value = response.json()
    detail = value.get('detail', {})
    return {e['code'] for e in value.get('errors', detail.get('errors', []) if isinstance(detail,dict) else [])}


def test_registry_and_empty_get_are_read_only():
    p = project()
    with connect() as db:
        count = db.execute('SELECT COUNT(*) FROM canvas_custom_documents').fetchone()[0]
    response = client.get(base(p).rsplit('/', 1)[0] + '/registry')
    assert response.status_code == 200, response.text
    registry = response.json()
    assert (registry['schema_version'], registry['max_nodes'], registry['max_edges']) == (1, 100, 200)
    types = {t['type']: t for t in registry['types']}
    assert set(types) == {'brief','script','character','scene','style','storyboard','shot','image_asset','video','output','comment','group'}
    for spec in types.values():
        assert spec['label'] and spec['label_en'] and spec['type_version'] == 1
        assert spec['config_schema']['additionalProperties'] is False
        for port in spec['inputs'] + spec['outputs']:
            assert port['id'] and port['type'] and port['label'] and port['label_en']
    assert next(v for v in types['shot']['inputs'] if v['id'] == 'characters')['multiple']
    doc = client.get(base(p)).json()
    assert doc['id'] == 'custom' and doc['nodes'] == doc['edges'] == []
    assert doc['definition_revision'] == doc['layout_revision'] == 0
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM canvas_custom_documents').fetchone()[0] == count
    assert client.get('/api/projects/missing/canvases/custom').status_code == 404
    assert client.get('/api/projects/missing/canvases/registry').status_code == 404


def test_save_history_layout_and_default_are_independent():
    p = project(); url = base(p)
    default = client.get(url.replace('/custom', '/default')).json()
    original = client.get(f'/api/projects/{p["id"]}').json()
    first = save(p, graph([node('a')]))
    assert first.status_code == 200, first.text
    layout = client.patch(url + '/layout', json={'expected_revision': 0, 'positions': {'a': {'x': 80, 'y': 90}}, 'viewport': {'x': 2, 'y': 3, 'zoom': 1.2}})
    assert layout.status_code == 200, layout.text
    second = save(p, graph([node('a'), node('b', 'comment', text='memo')]), 1)
    assert second.status_code == 200, second.text
    doc = second.json()
    assert (doc['definition_revision'], doc['layout_revision']) == (2, 1)
    assert doc['nodes'][0]['position'] == {'x':80, 'y':90}
    assert doc['nodes'][1]['position'] == {'x':10, 'y':20}
    history = client.get(url + '/definitions/1')
    assert history.status_code == 200, history.text
    assert len(history.json()['nodes']) == 1
    assert save(p, graph([]), 1).status_code == 409
    assert client.patch(url + '/layout', json={'expected_revision':0, 'positions':{}}).status_code == 409
    assert client.get(url.replace('/custom', '/default')).json() == default
    assert client.get(f'/api/projects/{p["id"]}').json() == original
    with connect() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('UPDATE workflow_definition_revisions SET definition_json=? WHERE project_id=?', ('{}', p['id']))
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?', (p['id'],)).fetchone()[0] == 0


def test_draft_missing_input_and_config_saves_but_validate_reports_it():
    p = project(); g = graph([node('v', 'video'), node('s', 'shot')])
    assert save(p, g).status_code == 200
    r = validate(p, g)
    assert r.status_code == 200 and not r.json()['valid']
    assert r.json()['structural_valid']
    assert all(e['blocking']=='execution' for e in r.json()['errors'])
    assert {'MISSING_INPUT', 'MISSING_CONFIG'} <= codes(r)
    assert {'code','node_id','port_id','message'} <= r.json()['errors'][0].keys()


def test_closure_follows_only_edges_and_deterministic_topology():
    p = project()
    nodes = [node('a'), node('b', 'script'), node('other'), node('memo', 'comment')]
    g = graph(nodes, [edge('ab', 'a', 'b')])
    result = validate(p, g, targets=['b']).json()
    assert result['target_closure'] == ['a','b']
    assert 'memo' not in result['topological_order']
    g['edges'] = []
    assert validate(p, g, targets=['b']).json()['target_closure'] == ['b']
    assert 'UNKNOWN_TARGET' in codes(validate(p, g, targets=['missing']))
    assert validate(p, g, targets=[]).json()['target_closure'] == []


@pytest.mark.parametrize('case,code', [
    ('duplicate_node','DUPLICATE_NODE'), ('duplicate_edge','DUPLICATE_EDGE'),
    ('duplicate_connection','DUPLICATE_EDGE'), ('self','SELF_LOOP'),
    ('unknown_node','UNKNOWN_NODE'), ('unknown_port','UNKNOWN_PORT'),
    ('mismatch','PORT_TYPE_MISMATCH'), ('multiple','MULTIPLE_INPUTS'),
    ('unknown_type','UNKNOWN_NODE_TYPE'), ('unknown_config','UNKNOWN_CONFIG'),
    ('runtime_config','UNKNOWN_CONFIG'), ('cycle','CYCLE_DETECTED')])
def test_bad_graph_rejected_atomically(case, code):
    p = project(); nodes = [node('a'),node('b','script'),node('c')]
    edges = [edge('ab','a','b')]
    if case == 'duplicate_node': nodes.append(node('a'))
    if case == 'duplicate_edge': edges.append(deepcopy(edges[0]))
    if case == 'duplicate_connection': edges.append(dict(edges[0], id='ab2'))
    if case == 'self': edges[0]['target'] = 'a'
    if case == 'unknown_node': edges[0]['source'] = 'missing'
    if case == 'unknown_port': edges[0]['source_port'] = 'missing'
    if case == 'mismatch': edges[0]['target_port'] = 'brief'; nodes[0]['type'] = 'image_asset'; edges[0]['source_port']='image'
    if case == 'multiple': edges.append(edge('cb','c','b'))
    if case == 'unknown_type': nodes[0]['type'] = 'http'
    if case == 'unknown_config': nodes[0]['config'] = {'url':'https://invalid.test'}
    if case == 'runtime_config': nodes[0]['config'] = {'jobId':'copied-task'}
    if case == 'cycle': edges.append(edge('ba','b','a','script','missing'))
    g = graph(nodes,edges)
    assert code in codes(validate(p,g)), validate(p,g).text
    assert not validate(p,g).json()['structural_valid']
    r = save(p,g)
    assert r.status_code == 422 and code in codes(r), r.text
    assert client.get(base(p)).json()['definition_revision'] == 0


@pytest.mark.parametrize('patch', [
    {'schema_version':2}, {'schema_version':True}, {'extra':1},
    {'nodes':[dict(node('a'), type_version=2)]},
    {'nodes':[node('../bad')]}, {'nodes':[dict(node('a'), jobId='forbidden')]},
    {'nodes':[dict(node('a'), taskId='forbidden')]},
    {'nodes':[dict(node('a'), position={'x':1e200,'y':0})]},
    {'nodes':[dict(node('a'), position={'x':None,'y':0})]},
    {'nodes':[node(f'n{i}') for i in range(101)]},
    {'edges':[edge(f'e{i}','a','b') for i in range(201)]},
])
def test_schema_hard_limits(patch):
    p = project(); g = graph(); g.update(patch)
    assert save(p,g).status_code == 422
    r = validate(p,g)
    assert r.status_code == 200 and not r.json()['valid'], r.text


@pytest.mark.parametrize('kind,key', [('character','version_id'),('scene','version_id'),('style','version_id'),('shot','shot_id'),('image_asset','asset_id')])
def test_missing_references_rejected_even_for_draft(kind,key):
    p = project(); g = graph([node('a',kind,**{key:'missing'})])
    assert save(p,g).status_code == 422
    assert 'INVALID_REFERENCE' in codes(validate(p,g))


def test_parallel_definition_writers_cas_and_layout_do_not_clobber():
    p = project(); assert save(p,graph([node('a')])).status_code == 200
    def writer(i):
        return save(p, graph([node('a'),node(f'copy{i}')]),1).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(writer,range(2))) == [200,409]
    def definition():
        return save(p,graph([node('a'),node('final')]),2)
    def layout():
        return client.patch(base(p)+'/layout',json={'expected_revision':0,'positions':{'a':{'x':91,'y':92}}})
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(definition),pool.submit(layout)]
        assert [f.result().status_code for f in futures] == [200,200]
    doc = client.get(base(p)).json()
    assert (doc['definition_revision'],doc['layout_revision']) == (3,1)
    assert doc['nodes'][0]['position'] == {'x':91,'y':92}


def stored_reference(p, kind):
    """Real project-scoped rows, in the shared disposable QA database only."""
    ident = str(uuid4()); pid = p['id']
    with connect() as db:
        if kind in {'character','scene','style'}:
            entity = str(uuid4()); variant = str(uuid4())
            db.execute('INSERT INTO visual_entities VALUES(?,?,?,?,?,?)',(entity,pid,kind,'Fixture',1,'offline'))
            db.execute('INSERT INTO visual_variants VALUES(?,?,?)',(variant,entity,'default'))
            db.execute('''INSERT INTO visual_versions(id,entity_id,project_id,version,variant_id,manifest_json,digest,created_at)
              VALUES(?,?,?,?,?,?,?,?)''',(ident,entity,pid,1,variant,'{}','fixture-digest','offline'))
        elif kind == 'shot':
            db.execute('INSERT INTO shots(id,project_id,sort_order,title,created_at) VALUES(?,?,?,?,?)',
                       (ident,pid,1,'Fixture shot','offline'))
        else:
            db.execute('INSERT INTO assets VALUES(?,?,?,?,?,?,?)',
                       (ident,pid,'fixture.png','image/png','/media/fixture.png',1,'offline'))
    return ident


@pytest.mark.parametrize('kind,key', [('character','version_id'),('scene','version_id'),('style','version_id'),('shot','shot_id'),('image_asset','asset_id')])
def test_real_local_references_accepted_and_foreign_references_isolated(kind,key):
    p = project(); foreign = project()
    local_id = stored_reference(p,kind); foreign_id = stored_reference(foreign,kind)
    valid_graph = graph([node('local',kind,**{key:local_id})])
    assert validate(p,valid_graph).json()['valid']
    assert save(p,valid_graph).status_code == 200
    before = client.get(base(p)).json()
    bad_graph = graph([node('foreign',kind,**{key:foreign_id})])
    report = validate(p,bad_graph).json()
    assert not report['structural_valid'] and report['errors'][0]['blocking']=='structure'
    assert save(p,bad_graph,1).status_code == 422
    assert client.get(base(p)).json() == before
    assert client.get(base(foreign)+'/definitions/1').status_code == 404


def test_visual_kind_mismatch_and_non_image_asset_rejected():
    p=project(); character=stored_reference(p,'character'); asset=stored_reference(p,'image_asset')
    with connect() as db:
        db.execute("UPDATE assets SET media_type='video/mp4' WHERE id=?",(asset,))
    assert save(p,graph([node('wrong','scene',version_id=character)])).status_code == 422
    assert save(p,graph([node('wrong','image_asset',asset_id=asset)])).status_code == 422


def test_complete_graph_and_edge_removal_change_only_actual_closure():
    p=project(); shot=stored_reference(p,'shot'); char1=stored_reference(p,'character'); char2=stored_reference(p,'character')
    g=graph([node('c1','character',version_id=char1), node('c2','character',version_id=char2),
             node('s','shot',shot_id=shot),node('v','video'),node('out','output'),node('note','comment',text='Display')],
            [edge('c1s','c1','s','character','characters',1),edge('c2s','c2','s','character','characters',0),
             edge('sv','s','v','shot','shot'),edge('vo','v','out','video','video')])
    response=validate(p,g,targets=['out']).json()
    assert response['valid'] and response['structural_valid']
    assert response['target_closure']==['c1','c2','s','v','out']
    assert save(p,g).status_code == 200
    g['edges'] = g['edges'][1:]
    report=validate(p,g,targets=['out']).json()
    assert report['valid'] and report['target_closure']==['c2','s','v','out']
    assert client.get(base(p)).json()['edges'][0]['order']==1


def test_exact_limits_allow_draft_and_preserve_multiple_input_orders():
    p=project()
    nodes=[node(f'c{i}','character') for i in range(50)]+[node(f's{i}','shot') for i in range(50)]
    edges=[edge(f'e{i}',f'c{i//50}',f's{i%50}','character','characters',i//50) for i in range(200)]
    g=graph(nodes,edges)
    report=validate(p,g).json()
    assert report['structural_valid'] and not report['valid']
    response=save(p,g)
    assert response.status_code == 200, response.text
    assert response.json()['edges']==edges


@pytest.mark.parametrize('body', [
    {'expected_revision': True,'positions':{}},
    {'expected_revision': 0,'positions':{'missing':{'x':0,'y':0}}},
    {'expected_revision': 0,'positions':{'a':{'x':True,'y':0}}},
    {'expected_revision': 0,'positions':{'a':{'x':'NaN','y':0}}},
    {'expected_revision': 0,'positions':{},'viewport':{'x':0,'y':0,'zoom':0}},
    {'expected_revision': 0,'positions':{},'nodes':[]},
])
def test_bad_layout_is_atomic(body):
    p=project(); assert save(p,graph([node('a')])).status_code==200
    before=client.get(base(p)).json()
    assert client.patch(base(p)+'/layout',json=body).status_code==422
    assert client.get(base(p)).json()==before


def test_parallel_layout_writers_and_explicit_viewport_reset():
    p=project(); assert save(p,graph([node('a')])).status_code==200
    def write(i):
        return client.patch(base(p)+'/layout',json={'expected_revision':0,'positions':{'a':{'x':i,'y':0}},
                                                  'viewport':{'x':0,'y':0,'zoom':1}}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(write,range(2)))==[200,409]
    r=client.patch(base(p)+'/layout',json={'expected_revision':1,'positions':{},'viewport':None})
    assert r.status_code==200 and r.json()['viewport'] is None
    assert r.json()['definition_revision']==1


def test_history_stays_immutable_across_delete_readd_and_schema_reinit():
    from backend.app.workflows.definition_repository import init_schema
    p=project(); assert save(p,graph([node('a')])).status_code==200
    original=client.get(base(p)+'/definitions/1').json()
    assert save(p,graph(),1).status_code==200
    new=node('a'); new['position']={'x':222,'y':333}
    assert save(p,graph([new]),2).json()['nodes'][0]['position']==new['position']
    init_schema(); init_schema()
    assert client.get(base(p)+'/definitions/1').json()==original
    assert [r['definition_revision'] for r in client.get(base(p)+'/definitions').json()['revisions']]==[3,2,1]
    with connect() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('DELETE FROM workflow_definition_revisions WHERE project_id=?',(p['id'],))


def test_validate_and_rejected_import_never_materialize_document_or_mutate_content():
    p=project(); before=client.get(f'/api/projects/{p["id"]}').json()
    for _ in range(2):
        assert validate(p,graph([node('v','video')])).json()['structural_valid']
        assert not validate(p,graph([node('bad','unknown')])).json()['structural_valid']
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM canvas_custom_documents WHERE project_id=?',(p['id'],)).fetchone()[0]==0
        assert db.execute('SELECT COUNT(*) FROM workflow_definition_revisions WHERE project_id=?',(p['id'],)).fetchone()[0]==0
    assert client.get(f'/api/projects/{p["id"]}').json()==before
