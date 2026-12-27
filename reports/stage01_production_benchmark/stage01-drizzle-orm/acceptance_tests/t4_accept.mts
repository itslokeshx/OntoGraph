import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const repo = process.argv[2];
const { isConfig } = await import(pathToFileURL(path.join(repo, 'drizzle-orm/src/utils.ts')).href);

class FakeDriver {}

const cases: [string, unknown, boolean][] = [
  ['empty', {}, true],
  ['mode default', { mode: 'default' }, true],
  ['mode planetscale', { mode: 'planetscale' }, true],
  ['mode undefined', { mode: undefined }, true],
  ['mode invalid', { mode: 'invalid' }, false],
  ['logger true', { logger: true }, true],
  ['logger false', { logger: false }, true],
  ['logger fn obj', { logger: { logQuery: () => {} } }, true],
  ['logger bad obj', { logger: { logQuery: 'nope' } }, false],
  ['logger+bad schema', { logger: true, schema: 'bad' }, false],
  ['logger+bad mode', { logger: true, mode: 'bad' }, false],
  ['logger+bad connection', { logger: false, connection: 123 }, false],
  ['mode+bad casing', { mode: 'default', casing: 123 }, false],
  ['schema+valid mode', { schema: { a: 1 }, mode: 'planetscale' }, true],
  ['casing+extra allowed', { casing: 'camelCase', trash: true }, true],
  ['only unknown', { trash: true }, false],
  ['client obj', { client: {} }, true],
  ['connection str', { connection: 'postgres://localhost/db' }, true],
  ['null proto empty', Object.create(null), true],
  ['null proto valid', Object.assign(Object.create(null), { casing: 'snake_case' }), true],
  ['null proto bad', Object.assign(Object.create(null), { trash: true }), false],
  ['null', null, false],
  ['undefined', undefined, false],
  ['string', 'postgres://localhost/db', false],
  ['number', 5, false],
  ['bigint', 5n, false],
  ['boolean', true, false],
  ['date', new Date(), false],
  ['array', [], false],
  ['class instance', new FakeDriver(), false],
];

let passed = 0;
let failed = 0;
for (const [name, input, expected] of cases) {
  try {
    const got = isConfig(input);
    assert.equal(got, expected, `got=${got} expected=${expected}`);
    console.log(`PASS: ${name}`);
    passed++;
  } catch (err) {
    console.error(`FAIL: ${name} :: ${err.message}`);
    failed++;
  }
}
console.log(`SUMMARY: passed=${passed} failed=${failed} total=${cases.length}`);
process.exit(failed ? 1 : 0);
