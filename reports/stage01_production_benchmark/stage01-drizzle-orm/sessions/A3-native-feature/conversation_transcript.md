# Conversation Transcript — A3 (native, T3)

- Session ID: `ses_d48ce1826ffe1b98S3uXEpAlHI`
- Model: `opencode/deepseek-v4.1-flash-free`
- Commit: `3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`

## [5] USER (`msg_2b731e7f0001EyBaESDIdKkMGN`)

## [6] ASSISTANT (`msg_2b731f09a0014w2wA1fqlxzkEN`)
- Tokens: `{"input": 3887, "output": 192, "reasoning": 7, "cache": {"read": 2560, "write": 0}}`
*[reasoning part: 30 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "pwd && ls && git status --short && git log --oneline -3"}`
- Output (489 bytes):
```text
/home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree
changelogs
CODE_OF_CONDUCT.md
CONTRIBUTING.md
docs
dprint.json
drizzle-arktype
drizzle-kit
drizzle-orm
drizzle-seed
drizzle-typebox
drizzle-valibot
drizzle-zod
eslint
eslint-plugin-drizzle
integration-tests
LICENSE
misc
node_modules
package.json
patches
pnpm-lock.yaml
pnpm-workspace.yaml
README.md
SECURITY.md
tsconfig.json
turbo.json
3bcb6a2 Merge pull request #6679 from drizzle-team/remove-unpublish-workflow

```
### Tool `shell` (`completed`)
- Input: `{"command": "grep -rn \"isDistinctFrom\\|isNotDistinctFrom\\|BinaryOperator\\|bindIfParam\" src/sql/expressions/conditions.ts | head -50"}`
- Output (67 bytes):
```text
grep: src/sql/expressions/conditions.ts: No such file or directory

```
### Tool `shell` (`completed`)
- Input: `{"command": "grep -n \"isNull\\|isNotNull\\|getOperators\" src/sql/expressions/conditions.ts src/relations.ts src/sql/index.ts src/index.ts drizzle-orm/src/index.ts 2>/dev/null | head -80"}`
- Output (24 bytes):
```text
(no output, exit code 0)
```

## [24] ASSISTANT (`msg_2b731fc44001pGZAOLkimri6dZ`)
- Tokens: `{"input": 459, "output": 150, "reasoning": 18, "cache": {"read": 6400, "write": 0}}`
*[reasoning part: 61 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && grep -rn \"BinaryOperator\\|bindIfParam\" src/sql/expressions/conditions.ts | head -50 && grep -n \"isNull\\|isNotNull\\|getOperators\" src/sql/expressions/conditions.ts src/relations.ts src/sql/index.ts src/index.ts | head -80"}`
- Output (3189 bytes):
```text
17:export function bindIfParam(value: unknown, column: SQLWrapper): SQLChunk {
32:export interface BinaryOperator {
62:export const eq: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
63:	return sql`${left} = ${bindIfParam(right, left)}`;
84:export const ne: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
85:	return sql`${left} <> ${bindIfParam(right, left)}`;
195:export const gt: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
196:	return sql`${left} > ${bindIfParam(right, left)}`;
215:export const gte: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
216:	return sql`${left} >= ${bindIfParam(right, left)}`;
233:export const lt: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
234:	return sql`${left} < ${bindIfParam(right, left)}`;
251:export const lte: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
252:	return sql`${left} <= ${bindIfParam(right, left)}`;
289:		return sql`${column} in ${values.map((v) => bindIfParam(v, column))}`;
292:	return sql`${column} in ${bindIfParam(values, column)}`;
330:		return sql`${column} not in ${values.map((v) => bindIfParam(v, column))}`;
333:	return sql`${column} not in ${bindIfParam(values, column)}`;
460:	return sql`${column} between ${bindIfParam(min, column)} and ${
461:		bindIfParam(
506:		bindIfParam(
510:	} and ${bindIfParam(max, column)}`;
640:		const array = sql`${bindIfParam(values, column)}`;
644:	return sql`${column} @> ${bindIfParam(values, column)}`;
688:		const array = sql`${bindIfParam(values, column)}`;
692:	return sql`${column} <@ ${bindIfParam(values, column)}`;
735:		const array = sql`${bindIfParam(values, column)}`;
739:	return sql`${column} && ${bindIfParam(values, column)}`;
src/sql/expressions/conditions.ts:50: * `isNull` instead.
src/sql/expressions/conditions.ts:60: * @see isNull for a way to test equality to NULL.
src/sql/expressions/conditions.ts:72: * `isNotNull` instead.
src/sql/expressions/conditions.ts:82: * @see isNotNull for a way to test whether a value is not null.
src/sql/expressions/conditions.ts:339: * it's recommended to use `isNull` and `notIsNull` for
src/sql/expressions/conditions.ts:347: *   .where(isNull(cars.discontinuedAt))
src/sql/expressions/conditions.ts:350: * @see isNotNull for the inverse of this test
src/sql/expressions/conditions.ts:352:export function isNull(value: SQLWrapper): SQL {
src/sql/expressions/conditions.ts:359: * it's recommended to use `isNull` and `notIsNull` for
src/sql/expressions/conditions.ts:367: *   .where(isNotNull(cars.discontinuedAt))
src/sql/expressions/conditions.ts:370: * @see isNull for the inverse of this test
src/sql/expressions/conditions.ts:372:export function isNotNull(value: SQLWrapper): SQL {
src/relations.ts:16:	isNotNull,
src/relations.ts:17:	isNull,
src/relations.ts:83:		readonly isNullable: TIsNullable,
src/relations.ts:93:			this.isNullable,
src/relations.ts:159:export function getOperators() {
src/relations.ts:169:		isNull,
src/relations.ts:170:		isNotNull,
src/relations.ts:186:export type Operators = ReturnType<typeof getOperators>;
src/relations.ts:335:					| (Equal<TRel['isNullable'], false> extends true ? null : never)

```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && ls tests/exports.test.ts && cat package.json | head -80"}`
- Output (1977 bytes):
```text
tests/exports.test.ts
{
	"name": "drizzle-orm",
	"version": "0.45.4",
	"description": "Drizzle ORM package for SQL databases",
	"type": "module",
	"scripts": {
		"p": "prisma generate --schema src/prisma/schema.prisma",
		"build": "pnpm p && scripts/build.ts",
		"b": "pnpm build",
		"test:types": "cd type-tests && tsc",
		"test": "vitest run",
		"pack": "(cd dist && npm pack --pack-destination ..) && rm -f package.tgz && mv *.tgz package.tgz",
		"publish": "npm publish package.tgz"
	},
	"main": "./index.cjs",
	"module": "./index.js",
	"types": "./index.d.ts",
	"sideEffects": false,
	"publishConfig": {
		"provenance": true
	},
	"repository": {
		"type": "git",
		"url": "git+https://github.com/drizzle-team/drizzle-orm.git"
	},
	"homepage": "https://orm.drizzle.team",
	"keywords": [
		"drizzle",
		"orm",
		"pg",
		"mysql",
		"singlestore",
		"postgresql",
		"postgres",
		"sqlite",
		"database",
		"sql",
		"typescript",
		"ts",
		"drizzle-orm"
	],
	"author": "Drizzle Team",
	"license": "Apache-2.0",
	"bugs": {
		"url": "https://github.com/drizzle-team/drizzle-orm/issues"
	},
	"peerDependencies": {
		"@aws-sdk/client-rds-data": ">=3",
		"@cloudflare/workers-types": ">=4",
		"@electric-sql/pglite": ">=0.2.0",
		"@libsql/client": ">=0.10.0",
		"@libsql/client-wasm": ">=0.10.0",
		"@neondatabase/serverless": ">=0.10.0",
		"@op-engineering/op-sqlite": ">=2",
		"@opentelemetry/api": "^1.4.1",
		"@planetscale/database": ">=1.13",
		"@prisma/client": "*",
		"@tidbcloud/serverless": "*",
		"@types/better-sqlite3": "*",
		"@types/pg": "*",
		"@types/sql.js": "*",
		"@upstash/redis": ">=1.34.7",
		"@vercel/postgres": ">=0.8.0",
		"@xata.io/client": "*",
		"better-sqlite3": ">=7",
		"bun-types": "*",
		"expo-sqlite": ">=14.0.0",
		"gel": ">=2",
		"knex": "*",
		"kysely": "*",
		"mysql2": ">=2",
		"@netlify/db": ">=0.4.0",
		"pg": ">=8",
		"postgres": ">=3",
		"sql.js": ">=1",
		"sqlite3": ">=5"
	},
	"peerDependenciesMeta": {
		"mysql2": {
			"optional": true

```

## [38] ASSISTANT (`msg_2b7320654001noGiWjeK2oEOrw`)
- Tokens: `{"input": 2409, "output": 203, "reasoning": 49, "cache": {"read": 6400, "write": 0}}`
*[reasoning part: 210 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && sed -n '1,130p' src/sql/expressions/conditions.ts && sed -n '330,390p' src/sql/expressions/conditions.ts"}`
- Output (4445 bytes):
```text
import { type AnyColumn, Column, type GetColumnData } from '~/column.ts';
import { is } from '~/entity.ts';
import { Table } from '~/table.ts';
import {
	isDriverValueEncoder,
	isSQLWrapper,
	Param,
	Placeholder,
	SQL,
	sql,
	type SQLChunk,
	type SQLWrapper,
	StringChunk,
	View,
} from '../sql.ts';

export function bindIfParam(value: unknown, column: SQLWrapper): SQLChunk {
	if (
		isDriverValueEncoder(column)
		&& !isSQLWrapper(value)
		&& !is(value, Param)
		&& !is(value, Placeholder)
		&& !is(value, Column)
		&& !is(value, Table)
		&& !is(value, View)
	) {
		return new Param(value, column);
	}
	return value as SQLChunk;
}

export interface BinaryOperator {
	<TColumn extends Column>(
		left: TColumn,
		right: GetColumnData<TColumn, 'raw'> | SQLWrapper,
	): SQL;
	<T>(left: SQL.Aliased<T>, right: T | SQLWrapper): SQL;
	<T extends SQLWrapper>(
		left: Exclude<T, SQL.Aliased | Column>,
		right: unknown,
	): SQL;
}

/**
 * Test that two values are equal.
 *
 * Remember that the SQL standard dictates that
 * two NULL values are not equal, so if you want to test
 * whether a value is null, you may want to use
 * `isNull` instead.
 *
 * ## Examples
 *
 * ```ts
 * // Select cars made by Ford
 * db.select().from(cars)
 *   .where(eq(cars.make, 'Ford'))
 * ```
 *
 * @see isNull for a way to test equality to NULL.
 */
export const eq: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
	return sql`${left} = ${bindIfParam(right, left)}`;
};

/**
 * Test that two values are not equal.
 *
 * Remember that the SQL standard dictates that
 * two NULL values are not equal, so if you want to test
 * whether a value is not null, you may want to use
 * `isNotNull` instead.
 *
 * ## Examples
 *
 * ```ts
 * // Select cars not made by Ford
 * db.select().from(cars)
 *   .where(ne(cars.make, 'Ford'))
 * ```
 *
 * @see isNotNull for a way to test whether a value is not null.
 */
export const ne: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
	return sql`${left} <> ${bindIfParam(right, left)}`;
};

/**
 * Combine a list of conditions with the `and` operator. Conditions
 * that are equal `undefined` are automatically ignored.
 *
 * ## Examples
 *
 * ```ts
 * db.select().from(cars)
 *   .where(
 *     and(
 *       eq(cars.make, 'Volvo'),
 *       eq(cars.year, 1950),
 *     )
 *   )
 * ```
 */
export function and(...conditions: (SQLWrapper | undefined)[]): SQL | undefined;
export function and(
	...unfilteredConditions: (SQLWrapper | undefined)[]
): SQL | undefined {
	const conditions = unfilteredConditions.filter(
		(c): c is Exclude<typeof c, undefined> => c !== undefined,
	);

	if (conditions.length === 0) {
		return undefined;
	}

	if (conditions.length === 1) {
		return new SQL(conditions);
	}

	return new SQL([
		new StringChunk('('),
		sql.join(conditions, new StringChunk(' and ')),
		new StringChunk(')'),
	]);
}

/**
 * Combine a list of conditions with the `or` operator. Conditions
 * that are equal `undefined` are automatically ignored.
 *
		return sql`${column} not in ${values.map((v) => bindIfParam(v, column))}`;
	}

	return sql`${column} not in ${bindIfParam(values, column)}`;
}

/**
 * Test whether an expression is NULL. By the SQL standard,
 * NULL is neither equal nor not equal to itself, so
 * it's recommended to use `isNull` and `notIsNull` for
 * comparisons to NULL.
 *
 * ## Examples
 *
 * ```ts
 * // Select cars that have no discontinuedAt date.
 * db.select().from(cars)
 *   .where(isNull(cars.discontinuedAt))
 * ```
 *
 * @see isNotNull for the inverse of this test
 */
export function isNull(value: SQLWrapper): SQL {
	return sql`${value} is null`;
}

/**
 * Test whether an expression is not NULL. By the SQL standard,
 * NULL is neither equal nor not equal to itself, so
 * it's recommended to use `isNull` and `notIsNull` for
 * comparisons to NULL.
 *
 * ## Examples
 *
 * ```ts
 * // Select cars that have been discontinued.
 * db.select().from(cars)
 *   .where(isNotNull(cars.discontinuedAt))
 * ```
 *
 * @s
```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && cat src/sql/index.ts && sed -n '1,120p' src/sql/expressions/index.ts && grep -n \"conditions\\|isNull\\|eq,\" src/index.ts | head -60"}`
- Output (166 bytes):
```text
export * from './expressions/index.ts';
export * from './functions/index.ts';
export * from './sql.ts';
export * from './conditions.ts';
export * from './select.ts';

```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && sed -n '1,210p' src/relations.ts && cat tests/exports.test.ts"}`
- Output (5783 bytes):
```text
import { type AnyTable, getTableUniqueName, type InferModelFromColumns, Table } from '~/table.ts';
import { type AnyColumn, Column } from './column.ts';
import { entityKind, is } from './entity.ts';
import { PrimaryKeyBuilder } from './pg-core/primary-keys.ts';
import {
	and,
	asc,
	between,
	desc,
	eq,
	exists,
	gt,
	gte,
	ilike,
	inArray,
	isNotNull,
	isNull,
	like,
	lt,
	lte,
	ne,
	not,
	notBetween,
	notExists,
	notIlike,
	notInArray,
	notLike,
	or,
} from './sql/expressions/index.ts';
import { type Placeholder, SQL, sql } from './sql/sql.ts';
import type { Assume, ColumnsWithTable, Equal, Simplify, ValueOrArray } from './utils.ts';

export abstract class Relation<TTableName extends string = string> {
	static readonly [entityKind]: string = 'Relation';

	declare readonly $brand: 'Relation';
	readonly referencedTableName: TTableName;
	fieldName!: string;

	constructor(
		readonly sourceTable: Table,
		readonly referencedTable: AnyTable<{ name: TTableName }>,
		readonly relationName: string | undefined,
	) {
		this.referencedTableName = referencedTable[Table.Symbol.Name] as TTableName;
	}

	abstract withFieldName(fieldName: string): Relation<TTableName>;
}

export class Relations<
	TTableName extends string = string,
	TConfig extends Record<string, Relation> = Record<string, Relation>,
> {
	static readonly [entityKind]: string = 'Relations';

	declare readonly $brand: 'Relations';

	constructor(
		readonly table: AnyTable<{ name: TTableName }>,
		readonly config: (helpers: TableRelationsHelpers<TTableName>) => TConfig,
	) {}
}

export class One<
	TTableName extends string = string,
	TIsNullable extends boolean = boolean,
> extends Relation<TTableName> {
	static override readonly [entityKind]: string = 'One';

	declare protected $relationBrand: 'One';

	constructor(
		sourceTable: Table,
		referencedTable: AnyTable<{ name: TTableName }>,
		readonly config:
			| RelationConfig<
				TTableName,
				string,
				AnyColumn<{ tableName: TTableName }>[]
			>
			| undefined,
		readonly isNullable: TIsNullable,
	) {
		super(sourceTable, referencedTable, config?.relationName);
	}

	withFieldName(fieldName: string): One<TTableName> {
		const relation = new One(
			this.sourceTable,
			this.referencedTable,
			this.config,
			this.isNullable,
		);
		relation.fieldName = fieldName;
		return relation;
	}
}

export class Many<TTableName extends string> extends Relation<TTableName> {
	static override readonly [entityKind]: string = 'Many';

	declare protected $relationBrand: 'Many';

	constructor(
		sourceTable: Table,
		referencedTable: AnyTable<{ name: TTableName }>,
		readonly config: { relationName: string } | undefined,
	) {
		super(sourceTable, referencedTable, config?.relationName);
	}

	withFieldName(fieldName: string): Many<TTableName> {
		const relation = new Many(
			this.sourceTable,
			this.referencedTable,
			this.config,
		);
		relation.fieldName = fieldName;
		return relation;
	}
}

export type TableRelationsKeysOnly<
	TSchema extends Record<string, unknown>,
	TTableName extends string,
	K extends keyof TSchema,
> = TSchema[K] extends Relations<TTableName> ? K : never;

export type ExtractTableRelationsFromSchema<
	TSchema extends Record<string, unknown>,
	TTableName extends string,
> = ExtractObjectValues<
	{
		[
			K in keyof TSchema as TableRelationsKeysOnly<
				TSchema,
				TTableName,
				K
			>
		]: TSchema[K] extends Relations<TTableName, infer TConfig> ? TConfig : never;
	}
>;

export type ExtractObjectValues<T> = T[keyof T];

export type ExtractRelationsFromTableExtraConfigSchema<
	TConfig extends unknown[],
> = ExtractObjectValues<
	{
		[
			K in keyof TConfig as TConfig[K] extends Relations<any> ? K
				: never
		]: TConfig[K] extends Relations<infer TRelationConfig> ? TRelationConfig
			: never;
	}
>;

export function getOperators() {
	return {
		and,
		between,
		eq,
		exists,
		gt,
		gte,
		ilike,
		inArray,
		isNull,
		isNotNull,
		like,
		lt,
		lte,
		ne,
		not,
		notBetween,
		notExists,
		notLike,
		notIlike
```

## [56] ASSISTANT (`msg_2b7321184001kBvdtZ97UC1J3K`)
- Tokens: `{"input": 3008, "output": 224, "reasoning": 152, "cache": {"read": 8960, "write": 0}}`
*[reasoning part: 623 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && ls src/sql && head -50 src/index.ts && echo \"---sql index---\" && cat src/sql/index.ts 2>/dev/null; echo \"---expressions index---\"; cat src/sql/expressions/index.ts 2>/dev/null; echo \"---package exports---\"; node -e \"const p=require('./package.json'); console.log(JSON.stringify(p.exports,null,2))\" | head -100"}`
- Output (711 bytes):
```text
expressions
functions
index.ts
sql.ts
export * from './alias.ts';
export * from './column-builder.ts';
export * from './column.ts';
export * from './entity.ts';
export * from './errors.ts';
export * from './logger.ts';
export * from './operations.ts';
export * from './query-promise.ts';
export * from './relations.ts';
export * from './sql/index.ts';
export * from './subquery.ts';
export * from './table.ts';
export * from './utils.ts';
export * from './view-common.ts';
---sql index---
export * from './expressions/index.ts';
export * from './functions/index.ts';
export * from './sql.ts';
---expressions index---
export * from './conditions.ts';
export * from './select.ts';
---package exports---
undefined

```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && sed -n '1,80p' src/sql/expressions/conditions.ts && grep -rn \"isNull\" src/index.ts src/sql/index.ts src/sql/expressions/index.ts 2>/dev/null; grep -rn \"getOperators\" -n src/relations.ts"}`
- Output (1923 bytes):
```text
import { type AnyColumn, Column, type GetColumnData } from '~/column.ts';
import { is } from '~/entity.ts';
import { Table } from '~/table.ts';
import {
	isDriverValueEncoder,
	isSQLWrapper,
	Param,
	Placeholder,
	SQL,
	sql,
	type SQLChunk,
	type SQLWrapper,
	StringChunk,
	View,
} from '../sql.ts';

export function bindIfParam(value: unknown, column: SQLWrapper): SQLChunk {
	if (
		isDriverValueEncoder(column)
		&& !isSQLWrapper(value)
		&& !is(value, Param)
		&& !is(value, Placeholder)
		&& !is(value, Column)
		&& !is(value, Table)
		&& !is(value, View)
	) {
		return new Param(value, column);
	}
	return value as SQLChunk;
}

export interface BinaryOperator {
	<TColumn extends Column>(
		left: TColumn,
		right: GetColumnData<TColumn, 'raw'> | SQLWrapper,
	): SQL;
	<T>(left: SQL.Aliased<T>, right: T | SQLWrapper): SQL;
	<T extends SQLWrapper>(
		left: Exclude<T, SQL.Aliased | Column>,
		right: unknown,
	): SQL;
}

/**
 * Test that two values are equal.
 *
 * Remember that the SQL standard dictates that
 * two NULL values are not equal, so if you want to test
 * whether a value is null, you may want to use
 * `isNull` instead.
 *
 * ## Examples
 *
 * ```ts
 * // Select cars made by Ford
 * db.select().from(cars)
 *   .where(eq(cars.make, 'Ford'))
 * ```
 *
 * @see isNull for a way to test equality to NULL.
 */
export const eq: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
	return sql`${left} = ${bindIfParam(right, left)}`;
};

/**
 * Test that two values are not equal.
 *
 * Remember that the SQL standard dictates that
 * two NULL values are not equal, so if you want to test
 * whether a value is not null, you may want to use
 * `isNotNull` instead.
 *
 * ## Examples
 *
 * ```ts
 * // Select cars not made by Ford
 * db.select().from(cars)
 *   .where(ne(cars.make, 'Ford'))
 * ```
159:export function getOperators() {
186:export type Operators = ReturnType<typeof getOperators>;

```

## [70] ASSISTANT (`msg_2b7321f2c001ddY1bYIcuuF64e`)
- Tokens: `{"input": 794, "output": 138, "reasoning": 90, "cache": {"read": 12288, "write": 0}}`
*[reasoning part: 414 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && grep -rn \"casing: 'snake_case'\" tests | head -30; grep -rn \"isNull\\|notIsNull\" tests | head -40"}`
- Output (441 bytes):
```text
tests/casing/mysql-to-snake.test.ts:34:const db = mysql(connect({}), { schema, casing: 'snake_case' });
tests/casing/mysql-to-snake.test.ts:35:const ps = planetscale(new Client({}), { schema, casing: 'snake_case' });
tests/casing/pg-to-snake.test.ts:32:const db = drizzle(postgres(''), { schema, casing: 'snake_case' });
tests/casing/sqlite-to-snake.test.ts:31:const db = drizzle(new Database(':memory:'), { schema, casing: 'snake_case' });

```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && grep -rn \"safer.*eq\\|Nullable\\|distinct\" src/sql/expressions src | head -40; ls tests | head -50"}`
- Output (4175 bytes):
```text
src/pg-proxy/session.ts:116:			const { fields, client, queryString, joinsNotNullableMap, customResultMapper, logger, typings } = this;
src/pg-proxy/session.ts:151:					: rows.map((row) => mapResultRow<T['execute']>(fields!, row, joinsNotNullableMap));
src/singlestore-core/columns/common.ts:99:	constructor(name: NonNullable<T['name']>, dataType: T['dataType'], columnType: T['columnType']) {
src/singlestore-core/db.ts:222:		 * Adds `distinct` expression to the select query.
src/singlestore-core/db.ts:228:		 * See docs: {@link https://orm.drizzle.team/docs/select#distinct}
src/singlestore-core/db.ts:257:				distinct: true,
src/singlestore-core/db.ts:361:	 * Adds `distinct` expression to the select query.
src/singlestore-core/db.ts:367:	 * See docs: {@link https://orm.drizzle.team/docs/select#distinct}
src/singlestore-core/db.ts:393:			distinct: true,
src/singlestore-core/table.ts:31:	override [Table.Symbol.Columns]!: NonNullable<T['columns']>;
src/singlestore-core/session.ts:155:	joinsNotNullableMap?: Record<string, boolean>;
src/singlestore-core/dialect.ts:312:		distinct,
src/singlestore-core/dialect.ts:351:		const distinctSql = distinct ? sql` distinct` : undefined;
src/singlestore-core/dialect.ts:437:			sql`${withSql}select${distinctSql} ${selection} from ${tableSql}${joinsSql}${whereSql}${groupBySql}${havingSql}${orderBySql}${limitSql}${offsetSql}${lockingClausesSql}`;
src/singlestore-core/dialect.ts:710:						): entry is [(typeof entry)[0], NonNullable<(typeof entry)[1]>] => !!entry[1],
src/singlestore-core/query-builders/select.ts:70:	private distinct: boolean | undefined;
src/singlestore-core/query-builders/select.ts:78:			distinct?: boolean;
src/singlestore-core/query-builders/select.ts:87:		this.distinct = config.distinct;
src/singlestore-core/query-builders/select.ts:127:				distinct: this.distinct,
src/singlestore-core/query-builders/select.ts:163:	protected joinsNotNullableMap: Record<string, boolean>;
src/singlestore-core/query-builders/select.ts:173:		{ table, fields, isPartialSelect, session, dialect, withList, distinct }: {
src/singlestore-core/query-builders/select.ts:180:			distinct: boolean | undefined;
src/singlestore-core/query-builders/select.ts:188:			distinct,
src/singlestore-core/query-builders/select.ts:199:		this.joinsNotNullableMap = typeof this.tableName === 'string' ? { [this.tableName]: true } : {};
src/singlestore-core/query-builders/select.ts:233:				if (Object.keys(this.joinsNotNullableMap).length === 1 && typeof baseTableName === 'string') {
src/singlestore-core/query-builders/select.ts:266:						this.joinsNotNullableMap[tableName] = false;
src/singlestore-core/query-builders/select.ts:270:						this.joinsNotNullableMap = Object.fromEntries(
src/singlestore-core/query-builders/select.ts:271:							Object.entries(this.joinsNotNullableMap).map(([key]) => [key, false]),
src/singlestore-core/query-builders/select.ts:273:						this.joinsNotNullableMap[tableName] = true;
src/singlestore-core/query-builders/select.ts:278:						this.joinsNotNullableMap[tableName] = true;
src/singlestore-core/query-builders/select.ts:282:						this.joinsNotNullableMap = Object.fromEntries(
src/singlestore-core/query-builders/select.ts:283:							Object.entries(this.joinsNotNullableMap).map(([key]) => [key, false]),
src/singlestore-core/query-builders/select.ts:285:						this.joinsNotNullableMap[tableName] = false;
src/singlestore-core/query-builders/select.ts:1002:		query.joinsNotNullableMap = this.joinsNotNullableMap;
src/singlestore-core/query-builders/query-builder.ts:78:				distinct: true,
src/singlestore-core/query-builders/query-builder.ts:108:			distinct: true,
src/singlestore-core/query-builders/select.types.ts:68:	distinct?: boolean;
src/expo-sqlite/session.ts:128:		const { fields, joinsNotNullableMap, query, logger, stmt, customResultMapper } = this;
src/expo-sqlite/session.ts:139:		return rows.map((row) => mapResultRow(fields!, row, joinsNotNullableMap));
src/expo-sqlite/session.ts:146:		const { fields, stmt, 
```

## [84] ASSISTANT (`msg_2b7322ec0001QOaBLJorGm4CSo`)
- Tokens: `{"input": 1678, "output": 145, "reasoning": 31, "cache": {"read": 13056, "write": 0}}`
*[reasoning part: 141 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && cat tests/casing/pg-to-snake.test.ts && cat tests/casing/sqlite-to-snake.test.ts"}`
- Output (15803 bytes):
```text
import postgres from 'postgres';
import { beforeEach, describe, it } from 'vitest';
import { alias, boolean, integer, pgSchema, pgTable, serial, text, union } from '~/pg-core';
import { drizzle } from '~/postgres-js';
import { relations } from '~/relations';
import { asc, eq, sql } from '~/sql';

const testSchema = pgSchema('test');
const users = pgTable('users', {
	id: serial().primaryKey(),
	firstName: text().notNull(),
	lastName: text().notNull(),
	// Test that custom aliases remain
	age: integer('AGE'),
});
const usersRelations = relations(users, ({ one }) => ({
	developers: one(developers),
}));
const developers = testSchema.table('developers', {
	userId: serial().primaryKey().references(() => users.id),
	usesDrizzleORM: boolean().notNull(),
});
const developersRelations = relations(developers, ({ one }) => ({
	user: one(users, {
		fields: [developers.userId],
		references: [users.id],
	}),
}));
const devs = alias(developers, 'devs');
const schema = { users, usersRelations, developers, developersRelations };

const db = drizzle(postgres(''), { schema, casing: 'snake_case' });

const usersCache = {
	'public.users.id': 'id',
	'public.users.firstName': 'first_name',
	'public.users.lastName': 'last_name',
	'public.users.AGE': 'age',
};
const developersCache = {
	'test.developers.userId': 'user_id',
	'test.developers.usesDrizzleORM': 'uses_drizzle_orm',
};
const cache = {
	...usersCache,
	...developersCache,
};

const fullName = sql`${users.firstName} || ' ' || ${users.lastName}`.as('name');

describe('postgres to snake case', () => {
	beforeEach(() => {
		db.dialect.casing.clearCache();
	});

	it('select', ({ expect }) => {
		const query = db
			.select({ name: fullName, age: users.age })
			.from(users)
			.leftJoin(developers, eq(users.id, developers.userId))
			.orderBy(asc(users.firstName));

		expect(query.toSQL()).toEqual({
			sql:
				'select "users"."first_name" || \' \' || "users"."last_name" as "name", "users"."AGE" from "users" left join "test"."developers" on "users"."id" = "test"."developers"."user_id" order by "users"."first_name" asc',
			params: [],
		});
		expect(db.dialect.casing.cache).toEqual(cache);
	});

	it('select (with alias)', ({ expect }) => {
		const query = db
			.select({ firstName: users.firstName })
			.from(users)
			.leftJoin(devs, eq(users.id, devs.userId));

		expect(query.toSQL()).toEqual({
			sql:
				'select "users"."first_name" from "users" left join "test"."developers" "devs" on "users"."id" = "devs"."user_id"',
			params: [],
		});
		expect(db.dialect.casing.cache).toEqual(cache);
	});

	it('with CTE', ({ expect }) => {
		const cte = db.$with('cte').as(db.select({ name: fullName }).from(users));
		const query = db.with(cte).select().from(cte);

		expect(query.toSQL()).toEqual({
			sql:
				'with "cte" as (select "first_name" || \' \' || "last_name" as "name" from "users") select "name" from "cte"',
			params: [],
		});
		expect(db.dialect.casing.cache).toEqual(usersCache);
	});

	it('with CTE (with query builder)', ({ expect }) => {
		const cte = db.$with('cte').as((qb) => qb.select({ name: fullName }).from(users));
		const query = db.with(cte).select().from(cte);

		expect(query.toSQL()).toEqual({
			sql:
				'with "cte" as (select "first_name" || \' \' || "last_name" as "name" from "users") select "name" from "cte"',
			params: [],
		});
		expect(db.dialect.casing.cache).toEqual(usersCache);
	});

	it('set operator', ({ expect }) => {
		const query = db
			.select({ firstName: users.firstName })
			.from(users)
			.union(db.select({ firstName: users.firstName }).from(users));

		expect(query.toSQL()).toEqual({
			sql: '(select "first_name" from "users") union (select "first_name" from "users")',
			params: [],
		});
		expect(db.dialect.casing.cache).toEqual(usersCache);
	});

	it('set operator (function)', ({ expect }) => {
		const query = union(
			db.select({ firstName: users.firstName }).from(users),
			db.select({ firstName: users.firstName }).from(users),
		);

		expect(query.t
```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && grep -rn \"isNull\\|isNotNull\" src/sql/expressions/conditions.ts src/index.ts src/sql/index.ts | cat; grep -rn \"where.*isNull\\|getOperators\" tests src | head -30"}`
- Output (1932 bytes):
```text
src/sql/expressions/conditions.ts:50: * `isNull` instead.
src/sql/expressions/conditions.ts:60: * @see isNull for a way to test equality to NULL.
src/sql/expressions/conditions.ts:72: * `isNotNull` instead.
src/sql/expressions/conditions.ts:82: * @see isNotNull for a way to test whether a value is not null.
src/sql/expressions/conditions.ts:339: * it's recommended to use `isNull` and `notIsNull` for
src/sql/expressions/conditions.ts:347: *   .where(isNull(cars.discontinuedAt))
src/sql/expressions/conditions.ts:350: * @see isNotNull for the inverse of this test
src/sql/expressions/conditions.ts:352:export function isNull(value: SQLWrapper): SQL {
src/sql/expressions/conditions.ts:359: * it's recommended to use `isNull` and `notIsNull` for
src/sql/expressions/conditions.ts:367: *   .where(isNotNull(cars.discontinuedAt))
src/sql/expressions/conditions.ts:370: * @see isNull for the inverse of this test
src/sql/expressions/conditions.ts:372:export function isNotNull(value: SQLWrapper): SQL {
src/singlestore-core/dialect.ts:10:	getOperators,
src/singlestore-core/dialect.ts:653:					? config.where(aliasedColumns, getOperators())
src/pg-core/dialect.ts:31:	getOperators,
src/pg-core/dialect.ts:1196:					? config.where(aliasedColumns, getOperators())
src/mysql-core/dialect.ts:10:	getOperators,
src/mysql-core/dialect.ts:706:					? config.where(aliasedColumns, getOperators())
src/mysql-core/dialect.ts:1050:					? config.where(aliasedColumns, getOperators())
src/relations.ts:159:export function getOperators() {
src/relations.ts:186:export type Operators = ReturnType<typeof getOperators>;
src/sql/expressions/conditions.ts:347: *   .where(isNull(cars.discontinuedAt))
src/gel-core/dialect.ts:19:	getOperators,
src/gel-core/dialect.ts:1187:					? config.where(aliasedColumns, getOperators())
src/sqlite-core/dialect.ts:11:	getOperators,
src/sqlite-core/dialect.ts:657:					? config.where(aliasedColumns, getOperators())

```

## [98] ASSISTANT (`msg_2b7323919001eQKIF8klBMEW3l`)
- Tokens: `{"input": 5643, "output": 65, "reasoning": 94, "cache": {"read": 14848, "write": 0}}`
*[reasoning part: 456 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && grep -rn \"isDistinctFrom\\|isNotDistinctFrom\" src tests type-tests | head -20"}`
- Output (24 bytes):
```text
(no output, exit code 0)
```

## [108] ASSISTANT (`msg_2b732458c001ia4XF0iY4CFZQK`)
- Tokens: `{"input": 188, "output": 736, "reasoning": 18, "cache": {"read": 20480, "write": 0}}`
*[reasoning part: 83 chars]*
### Tool `edit` (`completed`)
- Input: `{"newString": "export const ne: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {\n\treturn sql`${left} <> ${bindIfParam(right, left)}`;\n};\n\n/**\n * Test whether two values are distinct from each other, treating\n * NULL as a comparable value.\n *\n * Unlike `<>`, `isDistinctFrom` returns true when one value is NULL\n * and the other is not, and false when both values are NULL.\n *\n * ## Examples\n *\n * ```ts\n * // Select cars whose make is different from Ford, including NULLs\n * db.select().from(cars)\n *   .where(isDistinctFrom(cars.make, 'Ford'))\n * ```\n */\nexport const isDistinctFrom: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {\n\treturn sql`${left} is distinct from ${bindIfParam(right, left)}`;\n};\n\n/**\n * Test whether two values are not distinct from each other, treating\n * NULL as a comparable value.\n *\n * Unlike `=`, `isNotDistinctFrom` returns true when both values are NULL,\n * and false when one value is NULL and the other is not.\n *\n * ## Examples\n *\n * ```ts\n * // Select cars made by Ford or with a NULL make\n * db.select().from(cars)\n *   .where(isNotDistinctFrom(cars.make, 'Ford'))\n * ```\n */\nexport const isNotDi`
- Output (68 bytes):
```text
Edited drizzle-orm/src/sql/expressions/conditions.ts (1 replacement)
```
### Tool `edit` (`completed`)
- Input: `{"newString": "\tinArray,\n\tisDistinctFrom,\n\tisNotNull,\n\tisNotDistinctFrom,\n\tisNull,\n\tlike,", "oldString": "\tinArray,\n\tisNotNull,\n\tisNull,\n\tlike,", "path": "/home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree/drizzle-orm/src/relations.ts"}`
- Output (51 bytes):
```text
Edited drizzle-orm/src/relations.ts (1 replacement)
```
### Tool `edit` (`completed`)
- Input: `{"newString": "\t\tinArray,\n\t\tisDistinctFrom,\n\t\tisNull,\n\t\tisNotNull,\n\t\tisNotDistinctFrom,\n\t\tlike,", "oldString": "\t\tinArray,\n\t\tisNull,\n\t\tisNotNull,\n\t\tlike,", "path": "/home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree/drizzle-orm/src/relations.ts"}`
- Output (51 bytes):
```text
Edited drizzle-orm/src/relations.ts (1 replacement)
```

## [126] ASSISTANT (`msg_2b7325938001E1he1dy10kECBW`)
- Tokens: `{"input": 239, "output": 90, "reasoning": 122, "cache": {"read": 21248, "write": 0}}`
*[reasoning part: 558 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && pnpm vitest run tests/exports.test.ts tests/casing/pg-to-snake.test.ts tests/casing/sqlite-to-snake.test.ts", "timeout": 120000}`
- Output (58 bytes):
```text
/bin/bash: line 1: pnpm: command not found

Exit code: 127
```

## [136] ASSISTANT (`msg_2b73263b90018tY87vs7yK0PR6`)
- Tokens: `{"input": 481, "output": 68, "reasoning": 15, "cache": {"read": 21248, "write": 0}}`
*[reasoning part: 44 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && ls ../node_modules/.bin/vitest node_modules/.bin/vitest 2>/dev/null; which npm npx node"}`
- Output (167 bytes):
```text
node_modules/.bin/vitest
/home/loki/.nvm/versions/node/v26.15.1/bin/npm
/home/loki/.nvm/versions/node/v26.15.1/bin/npx
/home/loki/.nvm/versions/node/v26.15.1/bin/node

```

## [146] ASSISTANT (`msg_2b7326c1c001SsNI7EQn6a6S03`)
- Tokens: `{"input": 383, "output": 94, "reasoning": 1, "cache": {"read": 21504, "write": 0}}`
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && ./node_modules/.bin/vitest run tests/exports.test.ts tests/casing/pg-to-snake.test.ts tests/casing/sqlite-to-snake.test.ts", "timeout": 180000}`
- Output (3238 bytes):
```text

 RUN  v3.1.4 /home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree/drizzle-orm

 ✓ tests/casing/pg-to-snake.test.ts (12 tests) 21ms
 ✓ tests/exports.test.ts (448 tests) 413ms
   ✓ src/index.ts  369ms

⎯⎯⎯⎯⎯⎯ Failed Suites 1 ⎯⎯⎯⎯⎯⎯⎯

 FAIL  tests/casing/sqlite-to-snake.test.ts [ tests/casing/sqlite-to-snake.test.ts ]
Error: Could not locate the bindings file. Tried:
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/build/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/build/Debug/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/build/Release/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/out/Debug/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/Debug/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/out/Release/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/Release/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/build/default/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/compiled/26.15.1/linux/x64/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/addon-build/release/install-root/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/addon-build/debug/install-root/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/addon-build/default/install-root/better_sqlite3.node
 → /home/loki/Desktop/Testing/drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/lib/binding/node-v147-linux-x64/better_sqlite3.node
 ❯ bindings ../../../../drizzle-orm/node_modules/.pnpm/bindings@1.5.0/node_modules/bindings/bindings.js:126:9
 ❯ new Database ../../../../drizzle-orm/node_modules/.pnpm/better-sqlite3@11.10.0/node_modules/better-sqlite3/lib/database.js:48:64
 ❯ tests/casing/sqlite-to-snake.test.ts:31:20
     29| const schema = { users, usersRelations, developers, developersRelation…
     30| 
     31| const db = drizzle(new Database(':memory:'), { schema, casing: 'snake_…
       |                    ^
     32| 
     33| const usersCache = {

⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯[1/1]⎯


 Test Files  1 failed | 2 passed (3)
      Tests  460 passed (460)
   Start at  16:41:06
   Duration  2.88s (transform 830ms, setup 0ms, collect 2.83s, tests 434ms, environment 1ms, prepare 197ms)


Exit code: 1
```

## [154] ASSISTANT (`msg_2b7327fd4001ghPm2YoZlJWqYI`)
- Tokens: `{"input": 1341, "output": 77, "reasoning": 617, "cache": {"read": 21760, "write": 0}}`
*[reasoning part: 2803 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && grep -n \"type GetColumnData\" -A25 src/column.ts && ls node_modules/.bin | grep -E \"tsx|vite|tsc\""}`
- Output (578 bytes):
```text
138:export type GetColumnData<TColumn extends Column, TInferMode extends 'query' | 'raw' = 'query'> =
139-	// dprint-ignore
140-	TInferMode extends 'raw' // Raw mode
141-		? TColumn['_']['data'] // Just return the underlying type
142-		: TColumn['_']['notNull'] extends true // Query mode
143-		? TColumn['_']['data'] // Query mode, not null
144-		: TColumn['_']['data'] | null; // Query mode, nullable
145-
146-export type InferColumnsDataTypes<TColumns extends Record<string, Column>> = {
147-	[Key in keyof TColumns]: GetColumnData<TColumns[Key], 'query'>;
148-};
tsx
vitest

```

## [164] ASSISTANT (`msg_2b73297f4001Jcwp6JmcPY9dVY`)
- Tokens: `{"input": 436, "output": 69, "reasoning": 203, "cache": {"read": 23552, "write": 0}}`
*[reasoning part: 907 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && ls type-tests && grep -rn \"eq(.*null\\|isNull\\|BinaryOperator\" type-tests src | head -40"}`
- Output (2631 bytes):
```text
common
geldb
knex
kysely
mysql
pg
singlestore
sqlite
tsconfig.json
utils
utils.ts
type-tests/sqlite/select.ts:11:	isNull,
type-tests/sqlite/select.ts:400:		isNull(users.subClass),
type-tests/pg/select.ts:29:	isNull,
type-tests/pg/select.ts:452:			isNull(users.subClass),
type-tests/mysql/select.ts:12:	isNull,
type-tests/mysql/select.ts:321:		isNull(users.subClass),
type-tests/geldb/select.ts:29:	isNull,
type-tests/geldb/select.ts:453:			isNull(users.subClass),
type-tests/singlestore/select.ts:12:	isNull,
type-tests/singlestore/select.ts:389:		isNull(users.subClass),
src/aws-data-api/common/index.ts:12:	} else if (field.isNull !== undefined) {
src/aws-data-api/common/index.ts:67:		response.value = { isNull: true };
src/relations.ts:19:	isNull,
src/relations.ts:85:		readonly isNullable: TIsNullable,
src/relations.ts:95:			this.isNullable,
src/relations.ts:172:		isNull,
src/relations.ts:339:					| (Equal<TRel['isNullable'], false> extends true ? null : never)
src/sql/expressions/conditions.ts:32:export interface BinaryOperator {
src/sql/expressions/conditions.ts:50: * `isNull` instead.
src/sql/expressions/conditions.ts:60: * @see isNull for a way to test equality to NULL.
src/sql/expressions/conditions.ts:62:export const eq: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:84:export const ne: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:103:export const isDistinctFrom: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:122:export const isNotDistinctFrom: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:233:export const gt: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:253:export const gte: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:271:export const lt: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:289:export const lte: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
src/sql/expressions/conditions.ts:377: * it's recommended to use `isNull` and `notIsNull` for
src/sql/expressions/conditions.ts:385: *   .where(isNull(cars.discontinuedAt))
src/sql/expressions/conditions.ts:390:export function isNull(value: SQLWrapper): SQL {
src/sql/expressions/conditions.ts:397: * it's recommended to use `isNull` and `notIsNull` for
src/sql/expressions/conditions.ts:408: * @see isNull for the inverse of this test
src/sqlite-core/README.md:411:isNull(column)

```

## [174] ASSISTANT (`msg_2b732a7fe00131Su50AyqHWVfj`)
- Tokens: `{"input": 1011, "output": 77, "reasoning": 207, "cache": {"read": 24064, "write": 0}}`
*[reasoning part: 901 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && sed -n '1,60p' src/sqlite-proxy/driver.ts && sed -n '1,50p' src/postgres-js/driver.ts"}`
- Output (4196 bytes):
```text
import type { BatchItem, BatchResponse } from '~/batch.ts';
import { entityKind } from '~/entity.ts';
import { DefaultLogger } from '~/logger.ts';
import { createTableRelationsHelpers, extractTablesRelationalConfig } from '~/relations.ts';
import type { ExtractTablesWithRelations, RelationalSchemaConfig, TablesRelationalConfig } from '~/relations.ts';
import { BaseSQLiteDatabase } from '~/sqlite-core/db.ts';
import { SQLiteAsyncDialect } from '~/sqlite-core/dialect.ts';
import type { DrizzleConfig } from '~/utils.ts';
import { SQLiteRemoteSession } from './session.ts';

export interface SqliteRemoteResult<T = unknown> {
	rows?: T[];
}

export class SqliteRemoteDatabase<
	TSchema extends Record<string, unknown> = Record<string, never>,
> extends BaseSQLiteDatabase<'async', SqliteRemoteResult, TSchema> {
	static override readonly [entityKind]: string = 'SqliteRemoteDatabase';

	/** @internal */
	declare readonly session: SQLiteRemoteSession<TSchema, ExtractTablesWithRelations<TSchema>>;

	async batch<U extends BatchItem<'sqlite'>, T extends Readonly<[U, ...U[]]>>(
		batch: T,
	): Promise<BatchResponse<T>> {
		return this.session.batch(batch) as Promise<BatchResponse<T>>;
	}
}

export type AsyncRemoteCallback = (
	sql: string,
	params: any[],
	method: 'run' | 'all' | 'values' | 'get',
) => Promise<{ rows: any[] }>;

export type AsyncBatchRemoteCallback = (batch: {
	sql: string;
	params: any[];
	method: 'run' | 'all' | 'values' | 'get';
}[]) => Promise<{ rows: any[] }[]>;

export type RemoteCallback = AsyncRemoteCallback;

export function drizzle<TSchema extends Record<string, unknown> = Record<string, never>>(
	callback: RemoteCallback,
	config?: DrizzleConfig<TSchema>,
): SqliteRemoteDatabase<TSchema>;
export function drizzle<TSchema extends Record<string, unknown> = Record<string, never>>(
	callback: RemoteCallback,
	batchCallback?: AsyncBatchRemoteCallback,
	config?: DrizzleConfig<TSchema>,
): SqliteRemoteDatabase<TSchema>;
export function drizzle<TSchema extends Record<string, unknown> = Record<string, never>>(
	callback: RemoteCallback,
	batchCallback?: AsyncBatchRemoteCallback | DrizzleConfig<TSchema>,
	config?: DrizzleConfig<TSchema>,
): SqliteRemoteDatabase<TSchema> {
	const dialect = new SQLiteAsyncDialect({ casing: config?.casing });
	let logger;
	let cache;
import pgClient, { type Options, type PostgresType, type Sql } from 'postgres';
import { entityKind } from '~/entity.ts';
import { DefaultLogger } from '~/logger.ts';
import { PgDatabase } from '~/pg-core/db.ts';
import { PgDialect } from '~/pg-core/dialect.ts';
import {
	createTableRelationsHelpers,
	extractTablesRelationalConfig,
	type RelationalSchemaConfig,
	type TablesRelationalConfig,
} from '~/relations.ts';
import { type DrizzleConfig, isConfig } from '~/utils.ts';
import type { PostgresJsQueryResultHKT } from './session.ts';
import { PostgresJsSession } from './session.ts';

export class PostgresJsDatabase<
	TSchema extends Record<string, unknown> = Record<string, never>,
> extends PgDatabase<PostgresJsQueryResultHKT, TSchema> {
	static override readonly [entityKind]: string = 'PostgresJsDatabase';
}

function construct<TSchema extends Record<string, unknown> = Record<string, never>>(
	client: Sql,
	config: DrizzleConfig<TSchema> = {},
): PostgresJsDatabase<TSchema> & {
	$client: Sql;
} {
	const transparentParser = (val: any) => val;

	// Override postgres.js default date parsers: https://github.com/porsager/postgres/discussions/761
	for (const type of ['1184', '1082', '1083', '1114', '1182', '1185', '1115', '1231']) {
		client.options.parsers[type as any] = transparentParser;
		client.options.serializers[type as any] = transparentParser;
	}
	client.options.serializers['114'] = transparentParser;
	client.options.serializers['3802'] = transparentParser;

	const dialect = new PgDialect({ casing: config.casing });
	let logger;
	if (config.logger === true) {
		logger = new DefaultLogger();
	} else if (config.logger !== false) {
		logger = config.logger;
	}

	le
```

## [184] ASSISTANT (`msg_2b732b6f40018A1ylF2HsTs1Jo`)
- Tokens: `{"input": 1635, "output": 725, "reasoning": 211, "cache": {"read": 24832, "write": 0}}`
*[reasoning part: 831 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && cat > tests/tmp-distinct.test.ts <<'EOF'\nimport { describe, expect, it } from 'vitest';\nimport { drizzle as pgDrizzle } from '~/postgres-js';\nimport { drizzle as sqliteDrizzle } from '~/sqlite-proxy';\nimport { pgTable, text as pgText } from '~/pg-core';\nimport { sqliteTable, text as sqliteText } from '~/sqlite-core';\nimport { getOperators, relations } from '~/relations';\nimport { isDistinctFrom, isNotDistinctFrom, sql, eq } from '~/sql';\nimport postgres from 'postgres';\n\nconst pgUsers = pgTable('users', { firstName: pgText('firstName'), lastName: pgText('lastName') });\nconst sqliteUsers = sqliteTable('users', { firstName: sqliteText('firstName'), lastName: sqliteText('lastName') });\nconst pgDb = pgDrizzle(postgres(''), { casing: 'snake_case' });\nconst sqliteDb = sqliteDrizzle(async () => ({ rows: [] }), { casing: 'snake_case' });\n\ndescribe('distinct operators', () => {\n\tit('emits SQL for pg and sqlite with snake_case casing', () => {\n\t\tconst pgQuery = pgDb.select().from(pgUsers).where(isDistinctFrom(pgUsers.firstName, null)).toSQL();\n\t\tconst sqliteQuery = sqliteDb.select().from(sqliteUsers).where(isNotDistinctFrom(sqliteUsers.la`
- Output (1752 bytes):
```text

 RUN  v3.1.4 /home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree/drizzle-orm

 ❯ tests/tmp-distinct.test.ts (3 tests | 1 failed) 13ms
   × distinct operators > emits SQL for pg and sqlite with snake_case casing 10ms
     → expected 'select "firstName", "lastName" from "…' to be 'select "users"."first_name", "users".…' // Object.is equality
   ✓ distinct operators > supports aliases, expressions, literals and null 1ms
   ✓ distinct operators > exposes in getOperators 0ms

⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯

 FAIL  tests/tmp-distinct.test.ts > distinct operators > emits SQL for pg and sqlite with snake_case casing
AssertionError: expected 'select "firstName", "lastName" from "…' to be 'select "users"."first_name", "users".…' // Object.is equality

Expected: "select "users"."first_name", "users"."last_name" from "users" where "users"."first_name" is distinct from $1"
Received: "select "firstName", "lastName" from "users" where "users"."firstName" is distinct from $1"

 ❯ tests/tmp-distinct.test.ts:19:23
     17|   const pgQuery = pgDb.select().from(pgUsers).where(isDistinctFrom(pgU…
     18|   const sqliteQuery = sqliteDb.select().from(sqliteUsers).where(isNotD…
     19|   expect(pgQuery.sql).toBe('select "users"."first_name", "users"."last…
       |                       ^
     20|   expect(sqliteQuery.sql).toBe('select "users"."first_name", "users"."…
     21|  });

⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯[1/1]⎯


 Test Files  1 failed (1)
      Tests  1 failed | 2 passed (3)
   Start at  16:41:30
   Duration  960ms (transform 485ms, setup 0ms, collect 692ms, tests 13ms, environment 0ms, prepare 77ms)


Exit code: 1
```

## [194] ASSISTANT (`msg_2b732d2df0017adKtGcvVSZWD7`)
- Tokens: `{"input": 1596, "output": 711, "reasoning": 66, "cache": {"read": 26368, "write": 0}}`
*[reasoning part: 284 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && cat > tests/tmp-distinct.test.ts <<'EOF'\nimport { describe, expect, it } from 'vitest';\nimport { drizzle as pgDrizzle } from '~/postgres-js';\nimport { drizzle as sqliteDrizzle } from '~/sqlite-proxy';\nimport { pgTable, text as pgText } from '~/pg-core';\nimport { sqliteTable, text as sqliteText } from '~/sqlite-core';\nimport { getOperators } from '~/relations';\nimport { isDistinctFrom, isNotDistinctFrom, sql } from '~/sql';\nimport postgres from 'postgres';\n\nconst pgUsers = pgTable('users', { firstName: pgText(), lastName: pgText() });\nconst sqliteUsers = sqliteTable('users', { firstName: sqliteText(), lastName: sqliteText() });\nconst pgDb = pgDrizzle(postgres(''), { casing: 'snake_case' });\nconst sqliteDb = sqliteDrizzle(async () => ({ rows: [] }), { casing: 'snake_case' });\n\ndescribe('distinct operators', () => {\n\tit('emits SQL for pg and sqlite with snake_case casing', () => {\n\t\tconst pgQuery = pgDb.select().from(pgUsers).where(isDistinctFrom(pgUsers.firstName, null)).toSQL();\n\t\tconst sqliteQuery = sqliteDb.select().from(sqliteUsers).where(isNotDistinctFrom(sqliteUsers.lastName, 'x')).toSQL();\n\t\texpect(pgQuery.sql).toBe('sel`
- Output (1754 bytes):
```text

 RUN  v3.1.4 /home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree/drizzle-orm

 ❯ tests/tmp-distinct.test.ts (3 tests | 1 failed) 11ms
   × distinct operators > emits SQL for pg and sqlite with snake_case casing 9ms
     → expected 'select "first_name", "last_name" from…' to be 'select "users"."first_name", "users".…' // Object.is equality
   ✓ distinct operators > supports aliases, expressions, literals and null 1ms
   ✓ distinct operators > exposes in getOperators 0ms

⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯

 FAIL  tests/tmp-distinct.test.ts > distinct operators > emits SQL for pg and sqlite with snake_case casing
AssertionError: expected 'select "first_name", "last_name" from…' to be 'select "users"."first_name", "users".…' // Object.is equality

Expected: "select "users"."first_name", "users"."last_name" from "users" where "users"."first_name" is distinct from $1"
Received: "select "first_name", "last_name" from "users" where "users"."first_name" is distinct from $1"

 ❯ tests/tmp-distinct.test.ts:19:23
     17|   const pgQuery = pgDb.select().from(pgUsers).where(isDistinctFrom(pgU…
     18|   const sqliteQuery = sqliteDb.select().from(sqliteUsers).where(isNotD…
     19|   expect(pgQuery.sql).toBe('select "users"."first_name", "users"."last…
       |                       ^
     20|   expect(sqliteQuery.sql).toBe('select "users"."first_name", "users"."…
     21|  });

⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯[1/1]⎯


 Test Files  1 failed (1)
      Tests  1 failed | 2 passed (3)
   Start at  16:41:36
   Duration  998ms (transform 507ms, setup 0ms, collect 729ms, tests 11ms, environment 0ms, prepare 76ms)


Exit code: 1
```

## [204] ASSISTANT (`msg_2b732eac3001mT1X3R64GURlQj`)
- Tokens: `{"input": 1400, "output": 703, "reasoning": 55, "cache": {"read": 27904, "write": 0}}`
*[reasoning part: 227 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && cat > tests/tmp-distinct.test.ts <<'EOF'\nimport { describe, expect, it } from 'vitest';\nimport { drizzle as pgDrizzle } from '~/postgres-js';\nimport { drizzle as sqliteDrizzle } from '~/sqlite-proxy';\nimport { pgTable, text as pgText } from '~/pg-core';\nimport { sqliteTable, text as sqliteText } from '~/sqlite-core';\nimport { getOperators } from '~/relations';\nimport { isDistinctFrom, isNotDistinctFrom, sql } from '~/sql';\nimport postgres from 'postgres';\n\nconst pgUsers = pgTable('users', { firstName: pgText(), lastName: pgText() });\nconst sqliteUsers = sqliteTable('users', { firstName: sqliteText(), lastName: sqliteText() });\nconst pgDb = pgDrizzle(postgres(''), { casing: 'snake_case' });\nconst sqliteDb = sqliteDrizzle(async () => ({ rows: [] }), { casing: 'snake_case' });\n\ndescribe('distinct operators', () => {\n\tit('emits SQL for pg and sqlite with snake_case casing', () => {\n\t\tconst pgQuery = pgDb.select().from(pgUsers).where(isDistinctFrom(pgUsers.firstName, null)).toSQL();\n\t\tconst sqliteQuery = sqliteDb.select().from(sqliteUsers).where(isNotDistinctFrom(sqliteUsers.lastName, 'x')).toSQL();\n\t\texpect(pgQuery.sql).toBe('sel`
- Output (1671 bytes):
```text

 RUN  v3.1.4 /home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree/drizzle-orm

 ❯ tests/tmp-distinct.test.ts (3 tests | 1 failed) 12ms
   × distinct operators > emits SQL for pg and sqlite with snake_case casing 10ms
     → expected 'select "firstName", "lastName" from "…' to be 'select "first_name", "last_name" from…' // Object.is equality
   ✓ distinct operators > supports aliases, expressions, literals and null 1ms
   ✓ distinct operators > exposes in getOperators 0ms

⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯

 FAIL  tests/tmp-distinct.test.ts > distinct operators > emits SQL for pg and sqlite with snake_case casing
AssertionError: expected 'select "firstName", "lastName" from "…' to be 'select "first_name", "last_name" from…' // Object.is equality

Expected: "select "first_name", "last_name" from "users" where "users"."last_name" is not distinct from ?"
Received: "select "firstName", "lastName" from "users" where "users"."lastName" is not distinct from ?"

 ❯ tests/tmp-distinct.test.ts:20:27
     18|   const sqliteQuery = sqliteDb.select().from(sqliteUsers).where(isNotD…
     19|   expect(pgQuery.sql).toBe('select "first_name", "last_name" from "use…
     20|   expect(sqliteQuery.sql).toBe('select "first_name", "last_name" from …
       |                           ^
     21|  });
     22| 

⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯[1/1]⎯


 Test Files  1 failed (1)
      Tests  1 failed | 2 passed (3)
   Start at  16:41:42
   Duration  994ms (transform 504ms, setup 0ms, collect 711ms, tests 12ms, environment 0ms, prepare 90ms)


Exit code: 1
```

## [214] ASSISTANT (`msg_2b7330325001YS92kg2ObOoqY6`)
- Tokens: `{"input": 647, "output": 59, "reasoning": 99, "cache": {"read": 29952, "write": 0}}`
*[reasoning part: 450 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && sed -n '50,120p' src/sqlite-proxy/driver.ts"}`
- Output (1660 bytes):
```text
	batchCallback?: AsyncBatchRemoteCallback,
	config?: DrizzleConfig<TSchema>,
): SqliteRemoteDatabase<TSchema>;
export function drizzle<TSchema extends Record<string, unknown> = Record<string, never>>(
	callback: RemoteCallback,
	batchCallback?: AsyncBatchRemoteCallback | DrizzleConfig<TSchema>,
	config?: DrizzleConfig<TSchema>,
): SqliteRemoteDatabase<TSchema> {
	const dialect = new SQLiteAsyncDialect({ casing: config?.casing });
	let logger;
	let cache;
	let _batchCallback: AsyncBatchRemoteCallback | undefined;
	let _config: DrizzleConfig<TSchema> = {};

	if (batchCallback) {
		if (typeof batchCallback === 'function') {
			_batchCallback = batchCallback as AsyncBatchRemoteCallback;
			_config = config ?? {};
		} else {
			_batchCallback = undefined;
			_config = batchCallback as DrizzleConfig<TSchema>;
		}

		if (_config.logger === true) {
			logger = new DefaultLogger();
		} else if (_config.logger !== false) {
			logger = _config.logger;
			cache = _config.cache;
		}
	}

	let schema: RelationalSchemaConfig<TablesRelationalConfig> | undefined;
	if (_config.schema) {
		const tablesConfig = extractTablesRelationalConfig(
			_config.schema,
			createTableRelationsHelpers,
		);
		schema = {
			fullSchema: _config.schema,
			schema: tablesConfig.tables,
			tableNamesMap: tablesConfig.tableNamesMap,
		};
	}

	const session = new SQLiteRemoteSession(callback, dialect, schema, _batchCallback, { logger, cache });
	const db = new SqliteRemoteDatabase('async', dialect, session, schema) as SqliteRemoteDatabase<TSchema>;
	(<any> db).$cache = cache;
	if ((<any> db).$cache) {
		(<any> db).$cache['invalidate'] = cache?.onMutate;
	}
	return db;
}

```

## [224] ASSISTANT (`msg_2b7330d9400131Gx2cmEpWfJ4y`)
- Tokens: `{"input": 497, "output": 789, "reasoning": 374, "cache": {"read": 30720, "write": 0}}`
*[reasoning part: 1398 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && cat tsconfig.json && cat tsconfig.build.json 2>/dev/null | head -60"}`
- Output (264 bytes):
```text
{
	"extends": "../tsconfig.json",
	"compilerOptions": {
		"baseUrl": ".",
		"paths": {
			"~/*": ["src/*"]
		},
		"declaration": true,
		"outDir": "dist",
		"noEmit": true
	},
	"include": ["src", "scripts"]
}
{
	"extends": "./tsconfig.json",
	"include": ["src"]
}

```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && cat > tests/tmp-distinct.test.ts <<'EOF'\nimport { describe, expect, it } from 'vitest';\nimport { drizzle as pgDrizzle } from '~/postgres-js';\nimport { pgTable, text as pgText } from '~/pg-core';\nimport { SQLiteSyncDialect } from '~/sqlite-core/dialect';\nimport { sqliteTable, text as sqliteText } from '~/sqlite-core';\nimport { getOperators } from '~/relations';\nimport { isDistinctFrom, isNotDistinctFrom, sql } from '~/sql';\nimport postgres from 'postgres';\n\nconst pgUsers = pgTable('users', { firstName: pgText(), lastName: pgText() });\nconst sqliteUsers = sqliteTable('users', { firstName: sqliteText(), lastName: sqliteText() });\nconst pgDb = pgDrizzle(postgres(''), { casing: 'snake_case' });\nconst sqliteDialect = new SQLiteSyncDialect({ casing: 'snake_case' });\n\ndescribe('distinct operators', () => {\n\tit('emits SQL for pg with snake_case casing', () => {\n\t\tconst q = pgDb.select().from(pgUsers).where(isDistinctFrom(pgUsers.firstName, null)).toSQL();\n\t\texpect(q.sql).toBe('select \"first_name\", \"last_name\" from \"users\" where \"users\".\"first_name\" is distinct from $1');\n\t\texpect(q.params).toEqual([null]);\n\t});\n\n\tit('em`
- Output (330 bytes):
```text

 RUN  v3.1.4 /home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/worktree/drizzle-orm

 ✓ tests/tmp-distinct.test.ts (4 tests) 5ms

 Test Files  1 passed (1)
      Tests  4 passed (4)
   Start at  16:41:53
   Duration  937ms (transform 475ms, setup 0ms, collect 682ms, tests 5ms, environment 0ms, prepare 63ms)


```

## [238] ASSISTANT (`msg_2b7332d4d0015rF0pBF2fOWmHV`)
- Tokens: `{"input": 358, "output": 128, "reasoning": 124, "cache": {"read": 32256, "write": 0}}`
*[reasoning part: 529 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && ./node_modules/.bin/tsc -p tsconfig.json --noEmit", "timeout": 180000}`
- Output (85 bytes):
```text
/bin/bash: line 1: ./node_modules/.bin/tsc: No such file or directory

Exit code: 127
```
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && git status --short && git diff -- src/sql/expressions/conditions.ts src/relations.ts"}`
- Output (2261 bytes):
```text
 M src/relations.ts
 M src/sql/expressions/conditions.ts
diff --git a/drizzle-orm/src/relations.ts b/drizzle-orm/src/relations.ts
index adaee80..b9c1eee 100644
--- a/drizzle-orm/src/relations.ts
+++ b/drizzle-orm/src/relations.ts
@@ -13,7 +13,9 @@ import {
 	gte,
 	ilike,
 	inArray,
+	isDistinctFrom,
 	isNotNull,
+	isNotDistinctFrom,
 	isNull,
 	like,
 	lt,
@@ -166,8 +168,10 @@ export function getOperators() {
 		gte,
 		ilike,
 		inArray,
+		isDistinctFrom,
 		isNull,
 		isNotNull,
+		isNotDistinctFrom,
 		like,
 		lt,
 		lte,
diff --git a/drizzle-orm/src/sql/expressions/conditions.ts b/drizzle-orm/src/sql/expressions/conditions.ts
index 506e082..cd90420 100644
--- a/drizzle-orm/src/sql/expressions/conditions.ts
+++ b/drizzle-orm/src/sql/expressions/conditions.ts
@@ -85,6 +85,44 @@ export const ne: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
 	return sql`${left} <> ${bindIfParam(right, left)}`;
 };
 
+/**
+ * Test whether two values are distinct from each other, treating
+ * NULL as a comparable value.
+ *
+ * Unlike `<>`, `isDistinctFrom` returns true when one value is NULL
+ * and the other is not, and false when both values are NULL.
+ *
+ * ## Examples
+ *
+ * ```ts
+ * // Select cars whose make is different from Ford, including NULLs
+ * db.select().from(cars)
+ *   .where(isDistinctFrom(cars.make, 'Ford'))
+ * ```
+ */
+export const isDistinctFrom: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
+	return sql`${left} is distinct from ${bindIfParam(right, left)}`;
+};
+
+/**
+ * Test whether two values are not distinct from each other, treating
+ * NULL as a comparable value.
+ *
+ * Unlike `=`, `isNotDistinctFrom` returns true when both values are NULL,
+ * and false when one value is NULL and the other is not.
+ *
+ * ## Examples
+ *
+ * ```ts
+ * // Select cars made by Ford or with a NULL make
+ * db.select().from(cars)
+ *   .where(isNotDistinctFrom(cars.make, 'Ford'))
+ * ```
+ */
+export const isNotDistinctFrom: BinaryOperator = (left: SQLWrapper, right: unknown): SQL => {
+	return sql`${left} is not distinct from ${bindIfParam(right, left)}`;
+};
+
 /**
  * Combine a list of conditions with the `and` operator. Conditions
  * that are equal `undefined` are automatically ignored.

```

## [252] ASSISTANT (`msg_2b73338f5001g0dlVGYXLmYkEn`)
- Tokens: `{"input": 833, "output": 99, "reasoning": 101, "cache": {"read": 32768, "write": 0}}`
*[reasoning part: 393 chars]*
### Tool `shell` (`completed`)
- Input: `{"command": "cd drizzle-orm && ls ../node_modules/.bin/tsc node_modules/typescript/bin/tsc 2>/dev/null; ../node_modules/.bin/tsc -p tsconfig.json --noEmit", "timeout": 240000}`
- Output (649 bytes):
```text
../node_modules/.bin/tsc
src/prisma/mysql/driver.ts(3,10): error TS2305: Module '"@prisma/client"' has no exported member 'Prisma'.
src/prisma/mysql/driver.ts(34,33): error TS7006: Parameter 'client' implicitly has an 'any' type.
src/prisma/pg/driver.ts(3,10): error TS2305: Module '"@prisma/client"' has no exported member 'Prisma'.
src/prisma/pg/driver.ts(32,33): error TS7006: Parameter 'client' implicitly has an 'any' type.
src/prisma/sqlite/driver.ts(1,10): error TS2305: Module '"@prisma/client"' has no exported member 'Prisma'.
src/prisma/sqlite/driver.ts(22,33): error TS7006: Parameter 'client' implicitly has an 'any' type.

Exit code: 2
```

## [262] ASSISTANT (`msg_2b7336738001F3EQmDr7T00XyV`)
- Tokens: `{"input": 481, "output": 268, "reasoning": 217, "cache": {"read": 33536, "write": 0}}`
*[reasoning part: 969 chars]*
Implemented both null-safe comparison operators.

### Changes
- `drizzle-orm/src/sql/expressions/conditions.ts`
  - Added `isDistinctFrom` emitting `<left> is distinct from <right>`.
  - Added `isNotDistinctFrom` emitting `<left> is not distinct from <right>`.
  - Both use the existing `BinaryOperator` type and `bindIfParam` convention.
- `drizzle-orm/src/relations.ts`
  - Imported and exposed both operators through `getOperators()` for relational query `where` callbacks.

Exports are provided automatically through the existing `conditions.ts` → `expressions/index.ts` → `sql/index.ts` → `src/index.ts` re-export chain without conflicts.

### Verification
- `tests/exports.test.ts`: passed (448 tests).
- `tests/casing/pg-to-snake.test.ts`: passed (12 tests).
- Verified PostgreSQL and SQLite dialect SQL generation with `casing: 'snake_case'`, covering columns, `SQL.Aliased`, SQL expressions, literals, nulls, and `getOperators()` exposure.
- TypeScript check reported only pre-existing Prisma client generation errors in `src/prisma/*`; no errors in the changed files.

## [270] IDLE (`msg_2b7337734001Si9laQLomJ8J8s`)
