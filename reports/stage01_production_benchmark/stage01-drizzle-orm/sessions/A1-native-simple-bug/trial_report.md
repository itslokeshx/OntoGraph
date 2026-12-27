# Trial Report — A1 (`A1-native-simple-bug`)

1. **Trial ID:** `A1`
2. **OpenCode Session ID:** `ses_d48d3af96ffeJVdK163XFS9JgQ` (children: `[]`)
3. **Task Prompt (`sha256=dc81daebe2d8687b...`):** T1 (`parsePgArray`)
4. **Repository Commit SHA:** `3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`
5. **Model & Provider:** `opencode/deepseek-v4.1-flash-free`
6. **OntoGraph Enabled:** `False`
7. **Fresh Input Tokens:** `16184`
8. **Cached Read Tokens:** `119680`
9. **Cache Write Tokens:** `0`
10. **Output Tokens (excl. reasoning):** `2240`
11. **Reasoning Tokens:** `3415`
12. **Verified Normalized Total Tokens (incl. reasoning):** `141519` *(excl. reasoning ref: `138104`)*
13. **Model Request Count:** `10` (1:1 match with `step_finish` events)
14. **Native Tool Calls:** read=`4` grep=`0` glob=`0` shell=`5` edit=`3` write=`0`
15. **MCP Tool Calls:** direct=`0` indirect=`0` discovery=`0` tools_list=`0`
16. **Terminal Hook Activations:** `0`
17. **GNN Activation:** `N/A (native arm)`
18. **Wall-Clock Time:** `63348.12 ms` (test verification separate: `1570.5 ms`)
19. **Generated Changes:** `['drizzle-orm/src/pg-core/utils/array.ts', 'drizzle-orm/tests/parsePgArray.test.ts']`
20. **Test Results:** acceptance_rc=`0` (SUMMARY: passed=12 failed=0 total=12), regression_rc=`0`
21. **Final Correctness:** `PASS`
22. **Accounting Completeness:** `True` (exact_match_with_session_v2=`True`, formula verified in `token_accounting_schema.json`)
