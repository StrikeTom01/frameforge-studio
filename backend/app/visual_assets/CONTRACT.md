# Visual assets v1 — 2026-11-21

All paths below have `/api/projects/{project_id}` prefix. All routes enforce existing local/Origin protection. No model calls, image generation, filesystem copies or independent workflow engine.

| Method / path | Body | Result |
| --- | --- | --- |
| GET `/visual-assets` | — | `{entities, bindings, capabilities}` |
| POST `/visual-assets/entities` | `{kind:"character"\|"scene"\|"style",name}` | 201 Entity |
| POST `/visual-assets/entities/{entity_id}/versions` | VersionCreate below | 201 Version |
| POST `/visual-assets/versions/{version_id}/approve` | `{expected_digest,confirm:true,request_id:UUID}` | 200 Version |
| GET `/shots/{shot_id}/visual-bindings` | — | Binding, version 0 if absent |
| PUT `/shots/{shot_id}/visual-bindings` | BindingSave below | 200 Binding |
| GET `/shots/{shot_id}/visual-bindings/resolved?expected_digest=...` | — | Binding with resolved `references`, **no wrapper** |
| POST `/visual-assets/image-tasks` | — | 422 CAPABILITY_UNAVAILABLE, creates no task |

```ts
type Ref = {
  entity_id: string; version_id: string; view: string;
  purpose?: 'reference' | 'first_frame' | 'last_frame'; // default reference
};
type VersionCreate = {
  expected_version: number; // entity latest_version CAS, initially 0
  description?: string; // max 12,000 characters
  variant_key?: string; // default 'default'; Unicode word characters/hyphens, 1..80
  slots?: Record<string, string>; // existing project asset IDs, max 6
  attributes?: Record<string,string>; // max20 entries, key80/value2000
  style_version_id?: string | null;
};
type BindingSave = {
  expected_revision: number; expected_binding_version: number;
  character_refs?: Ref[]; scene_ref?: Ref | null; style_ref?: Ref | null;
  request_id?: string; // UUID: same body retry returns original receipt without revision bump
};
```

Entity: `{id,project_id,kind,name,latest_version,created_at,versions:Version[],variants:{id,key}[]}`. Versions newest first. Scene variant IDs are stable per entity/key; version numbers are monotonically increasing per entity across variants.

Version: `{id, schema_version, project_id, entity_id, kind, version, variant_id, variant_key, description, attributes, slots, slot_assets, style_version_id, style_digest, digest, approved, approval_id, approved_at, created_at}`. `slots` are asset IDs. `slot_assets[slot]` contains `{asset_id,sha256,width,height,media_type,byte_size,url,filename}`. Shared project assets endpoint remains unchanged.

Slots: character `front/side_left/side_right/back/portrait/sheet`; scene `main/alternate/detail`; style `reference`. Scene day/night variants use `variant_key`, including Chinese labels. Character approval requires front, one explicit side, back, with three distinct content hashes. Scene approval requires main. Style requires description or reference. Partial drafts are allowed. No automated identity-consistency claim: a human must review and explicitly approve each immutable version.

Binding: `{id, schema_version, project_id, shot_id, version, project_revision, digest, shot, character_refs, scene_ref, style_ref, references, created_at, stale, stale_reasons}`. Resolved references order: characters in submitted order, then scene, then style. Each reference has `{entity_id,version_id,version_digest,kind,view,purpose,asset_id,sha256,width,height,media_type,byte_size}`; resolved GET additionally includes `url,filename`. Display metadata is excluded from stored content digest. Image hashes, exact visual versions, reference order/purpose and shot content are included. No automatic conversion of a sheet to a frame. A sheet cannot be relabeled or reuploaded with the same bytes as a standalone frame. A style reference cannot be a first/last frame.

Use the existing asset upload before saving a visual version. Admission verifies actual PNG/JPEG/WebP bytes, MIME match, static frame, 16..8192 pixels per dimension, <=32 million pixels and <=15MiB. Local path containment and same-project ownership are enforced. The same asset ID cannot be assigned to two character identities; users may intentionally upload separate assets. Content validation cannot infer depicted identity or detect an undeclared contact sheet.

## Approval, invalidation and integration boundary

- Saving a candidate visual version or approving it does not auto-rebind shots or bump project revision. Shots keep exact old approved versions.
- Binding save is a SQLite transaction with project + binding CAS, increments project revision once, sets project `storyboard_review`, changes affected shot to draft, records existing version snapshots and an event. It preserves historical approval rows and never creates storyboard approval. Existing revision-based H3 quotes become invalid.
- Visual human approval uses the existing approvals table, target types `visual_character/visual_scene/visual_style`, immutable target version ID, canonical SHA-256 manifest digest recorded in reason with `visual-assets-v1` policy. It cannot substitute for existing script/storyboard approval. Old textual character/scene versions are not silently promoted into visual versions.
- Import `resolve_shot_bindings(project_id,shot_id,expected_digest=None)` for read-only resolution. For task creation/approval transactions use `resolve_shot_bindings_in_transaction(db,project_id,shot_id,expected_digest=None)` with the caller's existing SQLite connection. This avoids a separately opened connection observing stale committed state while the caller writes.
- Main-agent integration owns approval/compiler/P3 gates: include binding digest and frozen ordered references in approval/execution target; revalidate before accepting the quote/task. No auto-injected references, paid submissions or new execution engine exist in this module. Visual version approval alone is insufficient authorization to generate.
- Invalid/missing binding or stale content: resolved GET 409. Normal GET returns stale flag and reasons for repair. Missing/wrong-project entities/assets: 404. CAS/digest/approval conflict: 409. Invalid image/slot/schema: 422. Error detail is a string except standard FastAPI validation details.
- Same approval UUID/body is idempotent; UUID reuse for another target/body is 409. Binding UUID is optional but recommended for retry after lost responses. No version-save retries create duplicate versions: a repeated stale expected_version returns 409.

## Migration / rollback

Additive `CREATE TABLE/INDEX/TRIGGER IF NOT EXISTS` is initialized after assist. Uses existing project/assets/approval DB; no media duplication or legacy backfill. Versions and binding history reject UPDATE. Schema initialization is idempotent. To disable the feature, remove only visual init/router registration and UI entry; retain visual tables and historical approval rows for recovery. Do not drop tables or rewrite user data as rollback. No new Python dependency beyond existing Pillow.
