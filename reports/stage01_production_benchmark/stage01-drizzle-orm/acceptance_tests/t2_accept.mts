import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const repo = process.argv[2];
const load = (rel: string) => import(pathToFileURL(path.join(repo, 'drizzle-orm', rel)).href);

const { sql } = await load('src/sql/sql.ts');
const { PgDialect } = await load('src/pg-core/dialect.ts');
const { MySqlDialect } = await load('src/mysql-core/dialect.ts');
const { SingleStoreDialect } = await load('src/singlestore-core/dialect.ts');
const { SQLiteSyncDialect } = await load('src/sqlite-core/dialect.ts');

const pg = new PgDialect();
const mysql = new MySqlDialect();
const ss = new SingleStoreDialect();
const sqlite = new SQLiteSyncDialect();

const tests = [
  ['pg inline bigint positive', () => {
    assert.deepEqual(pg.sqlToQuery(sql`select ${123n}`.inlineParams()), { sql: 'select 123', params: [] });
  }],
  ['pg inline bigint negative and zero', () => {
    assert.deepEqual(pg.sqlToQuery(sql`select ${-9007199254740993n}, ${0n}`.inlineParams()), { sql: 'select -9007199254740993, 0', params: [] });
  }],
  ['mysql inline bigint', () => {
    assert.deepEqual(mysql.sqlToQuery(sql`select ${123n}`.inlineParams()), { sql: 'select 123', params: [] });
  }],
  ['singlestore inline bigint', () => {
    assert.deepEqual(ss.sqlToQuery(sql`select ${123n}`.inlineParams()), { sql: 'select 123', params: [] });
  }],
  ['sqlite inline bigint', () => {
    assert.deepEqual(sqlite.sqlToQuery(sql`select ${123n}`.inlineParams()), { sql: 'select 123', params: [] });
  }],
  ['mysql escapeString backslash and quote', () => {
    assert.equal(mysql.escapeString("a\\b'c"), "'a\\\\b''c'");
    assert.equal(mysql.escapeString("path\\to\\"), "'path\\\\to\\\\'");
  }],
  ['singlestore escapeString backslash and quote', () => {
    assert.equal(ss.escapeString("a\\b'c"), "'a\\\\b''c'");
    assert.equal(ss.escapeString("path\\to\\"), "'path\\\\to\\\\'");
  }],
  ['mysql inline string with backslash', () => {
    assert.deepEqual(mysql.sqlToQuery(sql`select ${"a\\b'c"}`.inlineParams()), { sql: "select 'a\\\\b''c'", params: [] });
  }],
  ['singlestore inline string with backslash', () => {
    assert.deepEqual(ss.sqlToQuery(sql`select ${"path\\to\\"}`.inlineParams()), { sql: "select 'path\\\\to\\\\'", params: [] });
  }],
  ['pg escapeString unchanged', () => {
    assert.equal(pg.escapeString("a\\b'c"), "'a\\b''c'");
    assert.deepEqual(pg.sqlToQuery(sql`select ${"a\\b'c"}`.inlineParams()), { sql: "select 'a\\b''c'", params: [] });
  }],
  ['sqlite escapeString unchanged', () => {
    assert.equal(sqlite.escapeString("a\\b'c"), "'a\\b''c'");
    assert.deepEqual(sqlite.sqlToQuery(sql`select ${"a\\b'c"}`.inlineParams()), { sql: "select 'a\\b''c'", params: [] });
  }],
  ['existing inline types preserved', () => {
    assert.deepEqual(pg.sqlToQuery(sql`select ${null}, ${true}, ${42}`.inlineParams()), { sql: 'select null, true, 42', params: [] });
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
