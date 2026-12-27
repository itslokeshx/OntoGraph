import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const repo = process.argv[2];
const load = (rel: string) => import(pathToFileURL(path.join(repo, 'drizzle-orm', rel)).href);

const rootMod = await load('src/index.ts');
const sqlMod = await load('src/sql/index.ts');
const exprMod = await load('src/sql/expressions/index.ts');
const relMod = await load('src/relations.ts');
const pgCore = await load('src/pg-core/index.ts');
const sqliteCore = await load('src/sqlite-core/index.ts');
const { PgDialect } = await load('src/pg-core/dialect.ts');
const { SQLiteSyncDialect } = await load('src/sqlite-core/dialect.ts');

const pgUsers = pgCore.pgTable('users', {
  id: pgCore.serial('id').primaryKey(),
  firstName: pgCore.text(),
  lastName: pgCore.text(),
});
const sqUsers = sqliteCore.sqliteTable('users', {
  id: sqliteCore.integer('id').primaryKey(),
  firstName: sqliteCore.text(),
});
const pg = new PgDialect({ casing: 'snake_case' });
const sq = new SQLiteSyncDialect({ casing: 'snake_case' });

const tests = [
  ['exported from conditions/expressions/sql/index', () => {
    assert.equal(typeof exprMod.isDistinctFrom, 'function');
    assert.equal(typeof exprMod.isNotDistinctFrom, 'function');
    assert.equal(typeof sqlMod.isDistinctFrom, 'function');
    assert.equal(typeof sqlMod.isNotDistinctFrom, 'function');
    assert.equal(typeof rootMod.isDistinctFrom, 'function');
    assert.equal(typeof rootMod.isNotDistinctFrom, 'function');
  }],
  ['wired into getOperators()', () => {
    const ops = relMod.getOperators();
    assert.equal(typeof ops.isDistinctFrom, 'function');
    assert.equal(typeof ops.isNotDistinctFrom, 'function');
  }],
  ['pg column vs literal with snake_case casing', () => {
    const q1 = pg.sqlToQuery(rootMod.isDistinctFrom(pgUsers.firstName, 'Alice'));
    assert.deepEqual(q1, { sql: '"users"."first_name" is distinct from $1', params: ['Alice'] });
    const q2 = pg.sqlToQuery(rootMod.isNotDistinctFrom(pgUsers.firstName, 'Alice'));
    assert.deepEqual(q2, { sql: '"users"."first_name" is not distinct from $1', params: ['Alice'] });
  }],
  ['pg column vs null uses param binding', () => {
    const q1 = pg.sqlToQuery(rootMod.isDistinctFrom(pgUsers.firstName, null));
    assert.deepEqual(q1, { sql: '"users"."first_name" is distinct from $1', params: [null] });
    const q2 = pg.sqlToQuery(rootMod.isNotDistinctFrom(pgUsers.firstName, null));
    assert.deepEqual(q2, { sql: '"users"."first_name" is not distinct from $1', params: [null] });
  }],
  ['pg column vs column does not bind', () => {
    const q1 = pg.sqlToQuery(rootMod.isDistinctFrom(pgUsers.firstName, pgUsers.lastName));
    assert.deepEqual(q1, { sql: '"users"."first_name" is distinct from "users"."last_name"', params: [] });
  }],
  ['sqlite column vs literal and null with snake_case casing', () => {
    const q1 = sq.sqlToQuery(rootMod.isDistinctFrom(sqUsers.firstName, 'Bob'));
    assert.deepEqual(q1, { sql: '"users"."first_name" is distinct from ?', params: ['Bob'] });
    const q2 = sq.sqlToQuery(rootMod.isNotDistinctFrom(sqUsers.firstName, null));
    assert.deepEqual(q2, { sql: '"users"."first_name" is not distinct from ?', params: [null] });
  }],
  ['SQL.Aliased and expression support', () => {
    const aliased = sqlMod.sql`${pgUsers.firstName}`.as('fn');
    const q1 = pg.sqlToQuery(rootMod.isDistinctFrom(aliased, 'X'));
    assert.equal(q1.sql.toLowerCase().includes('is distinct from'), true);
    assert.equal(q1.params.length, 1);
  }],
  ['relational getOperators() emits correct SQL', () => {
    const ops = relMod.getOperators();
    assert.deepEqual(pg.sqlToQuery(ops.isDistinctFrom(pgUsers.firstName, 'Z')), {
      sql: '"users"."first_name" is distinct from $1',
      params: ['Z'],
    });
    assert.deepEqual(sq.sqlToQuery(ops.isNotDistinctFrom(sqUsers.firstName, null)), {
      sql: '"users"."first_name" is not distinct from ?',
      params: [null],
    });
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
