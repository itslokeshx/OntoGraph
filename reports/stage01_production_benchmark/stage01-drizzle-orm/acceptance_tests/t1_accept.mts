import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const repo = process.argv[2];
const arrMod = await import(pathToFileURL(path.join(repo, 'drizzle-orm/src/pg-core/utils/array.ts')).href);
const { makePgArray, parsePgArray } = arrMod;

const tests = [
  ['roundtrip backslash/quote/comma/empty', () => {
    const inp = ['a\\b', 'c"d', 'e,f', ''];
    assert.deepEqual(parsePgArray(makePgArray(inp)), inp);
  }],
  ['double backslash roundtrip', () => {
    const inp = ['\\\\', 'end\\', '\\start'];
    assert.deepEqual(parsePgArray(makePgArray(inp)), inp);
  }],
  ['nested 2D backslash and braces', () => {
    const inp = [['a\\b', '{x,y}'], ['c\\"d', '']];
    assert.deepEqual(parsePgArray(makePgArray(inp)), inp);
  }],
  ['unquoted escaped backslash', () => {
    assert.deepEqual(parsePgArray('{a\\\\b,c}'), ['a\\b', 'c']);
  }],
  ['trailing empty element 1D', () => {
    assert.deepEqual(parsePgArray('{1,2,}'), ['1', '2', '']);
  }],
  ['two empty elements', () => {
    assert.deepEqual(parsePgArray('{,}'), ['', '']);
  }],
  ['leading empty element', () => {
    assert.deepEqual(parsePgArray('{,1,2}'), ['', '1', '2']);
  }],
  ['nested trailing/leading empty elements', () => {
    assert.deepEqual(parsePgArray('{{1,},{,2}}'), [['1', ''], ['', '2']]);
  }],
  ['empty array preserved', () => {
    assert.deepEqual(parsePgArray('{}'), []);
  }],
  ['empty nested array preserved', () => {
    assert.deepEqual(parsePgArray('{{}}'), [[]]);
  }],
  ['escaped backslash before quote', () => {
    assert.deepEqual(parsePgArray('{"a\\\\","b"}'), ['a\\', 'b']);
  }],
  ['escaped quote inside quoted', () => {
    assert.deepEqual(parsePgArray('{1,"two \\"three\\", four",5}'), ['1', 'two "three", four', '5']);
  }],
];

let passed = 0;
let failed = 0;
for (const [name, fn] of tests) {
  try {
    fn();
    console.log(`PASS: ${name}`);
    passed++;
  } catch (err) {
    console.error(`FAIL: ${name} :: ${err.message}`);
    failed++;
  }
}
console.log(`SUMMARY: passed=${passed} failed=${failed} total=${tests.length}`);
process.exit(failed ? 1 : 0);
