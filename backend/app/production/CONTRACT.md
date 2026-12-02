# Production integration contract

Main-thread integration required (worker does not own main.py or p3/api.py):
- Initialize `production.repository.init_schema()` after P2/P3/visual schema; include `production.api.router` with prefix `/api`.
- Implemented by this worker in authorized P3 service.py/visual_binding.py: retain `parameters.shot_id` even without visual binding; freeze `generation_tasks.shot_version_id` and private `_source_shot={shot_id,shot_version_id,project_revision}` server-side after normalization; reject client `_source_shot`; revalidate content/approval/source/binding before execution. Legacy bound tasks still use their existing frozen visual binding.
- QuickCreate integration: send `parameters.shot_id = project.shots[0].id` through ordinary quote/tasks, omit `binding_digest` when there is no saved visual binding. No implicit selection is done for multi-shot projects.
- Implemented in newly authorized connection.py: quote stores and compares `shot_id` separately from normalized model input + binding_digest. Swapping, dropping or adding a source shot after estimation returns 409, even with identical prompt/media parameters. Legacy no-source quotes remain valid only for no-source submissions. Rejected substitutions create no task/ledger and do not consume the original quote; exact valid replay remains idempotent.

GET `/api/projects/{pid}/production` and `/production/adoptions` return `{project_id,project_revision,shots:[{shot_id,current_shot_version_id,candidates,reference_assets,adoption,blockers}]}` in shot order.
`adoption` is null or `{id,project_id,shot_id,shot_version_id,project_revision,task_id,asset_id,asset,created_at,valid,invalid_reasons}`. Export must use only `valid=true`; never infer adoption from latest task or any project video. Revalidate inside export admission transaction via `application.project_state(db,pid)`.
Candidates contain `{task_id,shot_version_id,kind,mode,status,assets,eligible,invalid_reasons}`; historical candidates remain visible. Reference images are explicitly labeled and are not generated candidates.

POST `/api/projects/{pid}/shots/{sid}/adoptions`: `{task_id,asset_id,expected_revision,expected_shot_version_id,expected_adoption_id:null|string}`. Returns new adoption; 409 for stale CAS, content/approval/binding/version mismatch or unavailable output, 404 for wrong project/shot/task. Every accepted change appends a row; exact repeat is idempotent. Only completed real video output may become the shot's current film. Images and local previews remain visible but cannot count as finished film.

Validity is recomputed from current project revision/status/content approval, exact latest shot version/content, binding, task completion and local asset bytes. Upstream changes do not erase historical rows. No model calls occur in this module.

All production routes inherit `Depends(local_access)` using P3 `require_local`, matching visual_assets. Remote client, non-local Host, foreign Origin, and `Sec-Fetch-Site: cross-site` are rejected with 403 before any mutation. This does not create or substitute a content approval.

## Export worker handoff

`asset` is null or the actual project asset `{id,project_id,filename,media_type,url,size_bytes,created_at}`. `url` is a local `/media/...` reference. The adopted asset may remain present when the adoption is invalid; presence alone never authorizes export. `invalid_reasons` and `blockers` are human-readable string arrays. Each current shot is returned even if it has no candidate/adoption; deleted shots are excluded. History is retained in `production_adoptions`.

Inside an export admission transaction, call:

```python
from backend.app.production.application import project_state
state = project_state(db, project_id)
for shot in state['shots']:
    adopted = shot['adoption']
    # Reject missing / invalid adoption. Do not select another candidate implicitly.
    if not adopted or not adopted['valid']:
        raise HTTPException(409, '请先逐镜采用当前有效成片')
    # Freeze adopted['id'], ['task_id'], ['asset_id'], ['shot_version_id'],
    # project_revision and your export input hash in the export job.
```

Do not use a cached GET response as the sole export gate. Revalidate the frozen adoption IDs and asset hashes before rendering/delivery according to the export module's own concurrency policy.

Frontend ownership handoff: production changes to `frontend/src/App.tsx` are complete; the main thread may integrate `StudioTab='export'` and ExportWorkspace. No further App.tsx edits are planned by this worker.
