# Trial Report — A2 (`A2-native-complex-bug`)

1. **Trial ID:** `A2`
2. **OpenCode Session ID:** `ses_d48cefc31ffeddmuoCW86Aie5P` (children: `[]`)
3. **Task Prompt (`sha256=7d359fc0f73f4052...`):** Investigate and fix two SQL literal inlining and string-escaping defects in `drizzle-orm`:
1. Calling `.inlineParams()` on a `sql` query with a `bigint` parameter (for example ``sql`select ${123n}`.in...
4. **Repository Commit SHA:** `3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`
5. **Model & Provider:** `opencode/deepseek-v4.1-flash-free`
6. **OntoGraph Enabled:** `False`
7. **Fresh Input Tokens:** `19612`
8. **Cached Read Tokens:** `187904`
9. **Cache Write Tokens:** `0`
10. **Output Tokens:** `2659`
11. **Reasoning Tokens:** `914`
12. **Normalized Total Tokens:** `211089`
13. **Model Request Count:** `14`
14. **Native Tool Calls:** read=`1` grep=`0` glob=`0` shell=`17` edit=`3` write=`1`
15. **MCP Tool Calls:** direct=`0` indirect=`0` discovery=`0` tools_list=`0`
16. **Terminal Hook Activations:** `0` (modified: `0`)
17. **GNN Activation:** `N/A (native arm)`
18. **Wall-Clock Time:** `49685.86 ms` (test verification separate: `1592.71 ms`)
19. **Generated Changes:** `['drizzle-orm/src/mysql-core/dialect.ts', 'drizzle-orm/src/singlestore-core/dialect.ts', 'drizzle-orm/src/sql/sql.ts']`
20. **Test Results:** acceptance_rc=`0` (SUMMARY: passed=12 failed=0 total=12), regression_rc=`0`
21. **Final Correctness:** `PASS`
22. **Accounting Completeness:** `True` (exact_match_with_session_v2=`True`, schema_hints=`['verified_opencode_v2_excl_cache_excl_reasoning']`)
