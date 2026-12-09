import { BaseSequencer } from 'vitest/node';
import { place, readTimings, timingKey } from './test-groups.mjs';

export default class TimedSequencer extends BaseSequencer {
  shard(files) {
    const { index, count } = this.ctx.config.shard;
    const keys = files.map(file => timingKey(file.moduleId));
    const selected = new Set(place([...new Set(keys)], readTimings(), index, count));
    return files.filter((_, index) => selected.has(keys[index]));
  }
}
