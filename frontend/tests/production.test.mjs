import test from 'node:test';
import assert from 'node:assert/strict';
import { shotDraft, taskShotId } from '../src/features/production/model.ts';

test('shot selection loads exact duration, prompt and source even without visuals', () => {
  assert.deepEqual(shotDraft({id:'s2',prompt:'walking',camera:'pan',duration_sec:7}), {selectedShot:'s2',prompt:'walking；pan',duration:7});
  assert.equal(taskShotId({parameters:{shot_id:'s2'}}),'s2');
  assert.equal(taskShotId({parameters:{}}),'');
});
