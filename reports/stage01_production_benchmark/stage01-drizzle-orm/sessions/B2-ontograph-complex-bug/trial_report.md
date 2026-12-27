# Trial Report — B2 (`B2-ontograph-complex-bug`)

1. **Trial ID:** `B2`
2. **OpenCode Session ID:** `ses_d48d045d3ffeU1vOpaJA0fsfpH` (children: `[]`)
3. **Task Prompt (`sha256=7d359fc0f73f4052...`):** Investigate and fix two SQL literal inlining and string-escaping defects in `drizzle-orm`:
1. Calling `.inlineParams()` on a `sql` query with a `bigint` parameter (for example ``sql`select ${123n}`.in...
4. **Repository Commit SHA:** `3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`
5. **Model & Provider:** `opencode/deepseek-v4.1-flash-free`
6. **OntoGraph Enabled:** `True`
7. **Fresh Input Tokens:** `27547`
8. **Cached Read Tokens:** `317440`
9. **Cache Write Tokens:** `0`
10. **Output Tokens:** `3672`
11. **Reasoning Tokens:** `1352`
12. **Normalized Total Tokens:** `350011`
13. **Model Request Count:** `18`
14. **Native Tool Calls:** read=`9` grep=`3` glob=`0` shell=`13` edit=`3` write=`0`
15. **MCP Tool Calls:** direct=`0` indirect=`1` discovery=`0` tools_list=`1`
16. **Terminal Hook Activations:** `1` (modified: `1`)
17. **GNN Activation:** `server_log_gnn_events=2 (verify ontograph_telemetry.json)`
18. **Wall-Clock Time:** `72045.08 ms` (test verification separate: `2427.04 ms`)
19. **Generated Changes:** `['drizzle-orm/src/mysql-core/dialect.ts', 'drizzle-orm/src/singlestore-core/dialect.ts', 'drizzle-orm/src/sql/sql.ts']`
20. **Test Results:** acceptance_rc=`0` (SUMMARY: passed=12 failed=0 total=12), regression_rc=`0`
21. **Final Correctness:** `PASS`
22. **Accounting Completeness:** `True` (exact_match_with_session_v2=`True`, schema_hints=`['verified_opencode_v2_excl_cache_excl_reasoning']`)
