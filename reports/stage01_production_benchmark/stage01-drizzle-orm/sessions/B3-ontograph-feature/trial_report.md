# Trial Report — B3 (`B3-ontograph-feature`)

1. **Trial ID:** `B3`
2. **OpenCode Session ID:** `ses_d48cc5cb4ffeB9bOyGGrtW6p64` (children: `[]`)
3. **Task Prompt (`sha256=a7cfa79c267fe5ed...`):** Implement two new null-safe SQL comparison operators in `drizzle-orm`: `isDistinctFrom` and `isNotDistinctFrom`.

Requirements:
- Follow the existing `BinaryOperator` and `bindIfParam` conventions so ...
4. **Repository Commit SHA:** `3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`
5. **Model & Provider:** `opencode/deepseek-v4.1-flash-free`
6. **OntoGraph Enabled:** `True`
7. **Fresh Input Tokens:** `21279`
8. **Cached Read Tokens:** `140544`
9. **Cache Write Tokens:** `0`
10. **Output Tokens:** `2749`
11. **Reasoning Tokens:** `1342`
12. **Normalized Total Tokens:** `165914`
13. **Model Request Count:** `10`
14. **Native Tool Calls:** read=`6` grep=`2` glob=`0` shell=`12` edit=`3` write=`0`
15. **MCP Tool Calls:** direct=`0` indirect=`0` discovery=`0` tools_list=`1`
16. **Terminal Hook Activations:** `4` (modified: `4`)
17. **GNN Activation:** `server_log_gnn_events=0 (verify ontograph_telemetry.json)`
18. **Wall-Clock Time:** `135239.43 ms` (test verification separate: `3980.48 ms`)
19. **Generated Changes:** `['drizzle-orm/src/relations.ts', 'drizzle-orm/src/sql/expressions/conditions.ts']`
20. **Test Results:** acceptance_rc=`1` (SUMMARY: passed=4 failed=4 total=8), regression_rc=`0`
21. **Final Correctness:** `PARTIAL`
22. **Accounting Completeness:** `True` (exact_match_with_session_v2=`True`, schema_hints=`['verified_opencode_v2_excl_cache_excl_reasoning']`)
