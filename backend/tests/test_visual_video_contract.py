import pytest
from fastapi import HTTPException

def test_bound_generation_cannot_drop_or_replace_references(monkeypatch):
    from backend.app.p3.visual_binding import bind_parameters
    from backend.app.visual_assets import application
    manifest={'id':'binding','digest':'approved-hash','references':[{'asset_id':'A','purpose':'reference','view':'front'},{'asset_id':'B','purpose':'reference','view':'main'}]}
    monkeypatch.setattr(application,'resolve_shot_bindings',lambda *a,**kw:manifest)
    p=bind_parameters('p',{'shot_id':'shot','binding_digest':'approved-hash','mode':'reference','image_asset_ids':['A','B']})
    assert p['image_asset_ids']==['A','B'] and p['visual_binding']['id']=='binding'
    for wrong in [{'image_asset_ids':['B','A']},{'mode':'text-to-video'},{'binding_digest':'old'}]:
        with pytest.raises(HTTPException):bind_parameters('p',{'shot_id':'shot','binding_digest':'approved-hash','mode':'reference','image_asset_ids':['A','B'],**wrong})

def test_unbound_mode_remains_compatible_but_cannot_forge_binding():
    from backend.app.p3.visual_binding import bind_parameters
    assert bind_parameters('p',{'prompt':'hello'})=={'prompt':'hello'}
    with pytest.raises(HTTPException):bind_parameters('p',{'binding_digest':'forged'})
