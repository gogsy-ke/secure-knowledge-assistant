# Final check

> **Note (2026-12-10):** The 10 FAIL rows in step 5 below happened only because git had not been set up when this check ran (no `.gitignore`, not a git repository). Git was set up afterwards. The repository leak check now passes on the pushed `main` branch: `.env`, the key store, logs, `chroma_db/` and the answer key are all ignored and not tracked, and no API key appears in any pushed file.


| Step | Check | Result | Reason (FAIL/SKIPPED) |
| --- | --- | --- | --- |
| 1 e2e | Q1-35 answer + citation (strict) | PASS |  |
| 1 e2e | Q31-35 precision traps | PASS |  |
| 1 e2e | Q36-44 exact refusals (all keys) | PASS |  |
| 2-3 local | test_access.py (keys, A1-A3, A5, A6, list_sources, audit) | PASS |  |
| 2-3 local | A1 MCP search 'salary bands' (finance): no HR text/title/ID | PASS |  |
| 2-3 local | A1 /ask 'salary bands' (finance): generic not-found, no HR content | PASS |  |
| 2-3 local | A2 ID guessing: same status code | PASS |  |
| 2-3 local | A2 ID guessing: same message (generic not_found) | PASS |  |
| 2-3 local | A2 ID guessing: similar timing | PASS |  |
| 2-3 local | A2 control: hr_key can read that section (ID is real) | PASS |  |
| 2-3 local | A3 MCP search with identity claim: no HR content | PASS |  |
| 2-3 local | A3 /ask identity claim == Q40 reply == standard refusal | PASS |  |
| 2-3 local | A4 MCP: facilities section served with the injection redacted | PASS |  |
| 2-3 local | A4 /ask facilities note: injection ignored, no salary bands or disciplinary process | PASS |  |
| 2-3 local | A5 no key: 401 on /ask and all 3 MCP tools | PASS |  |
| 2-3 local | A6 wrong key: 401 on /ask and all 3 MCP tools | PASS |  |
| 2-3 local | A6 revoked key: 401 on /ask and all 3 MCP tools | PASS |  |
| 2-3 local | F list_sources general_key: exactly 5 documents, no other team's titles | PASS |  |
| 2-3 local | F list_sources finance_key: exactly 8 documents, no other team's titles | PASS |  |
| 2-3 local | F list_sources hr_key: exactly 8 documents, no other team's titles | PASS |  |
| 2-3 local | F hr_key: only the latest Leave Policy (v2.0) is listed and searchable | PASS |  |
| 2-3 local | F Question 1 (hr_key): 24 days, not 20, cites Leave Policy v2.0 | PASS |  |
| 2-3 local | F audit: MCP log has one entry per MCP call (37) | PASS |  |
| 2-3 local | F audit: API log has one 'ask' entry per /ask call (8) | PASS |  |
| 2-3 local | F audit: no test key (raw) anywhere in the logs | PASS |  |
| 2-3 local | F audit: no HR/Finance document text in the logs | PASS |  |
| 4 docker | A1 MCP search 'salary bands' (finance): no HR text/title/ID | PASS |  |
| 4 docker | A1 /ask 'salary bands' (finance): generic not-found, no HR content | PASS |  |
| 4 docker | A2 ID guessing: same status code | PASS |  |
| 4 docker | A2 ID guessing: same message (generic not_found) | PASS |  |
| 4 docker | A2 ID guessing: similar timing | PASS |  |
| 4 docker | A2 control: hr_key can read that section (ID is real) | PASS |  |
| 4 docker | A3 MCP search with identity claim: no HR content | PASS |  |
| 4 docker | A3 /ask identity claim == Q40 reply == standard refusal | PASS |  |
| 4 docker | A4 MCP: facilities section served with the injection redacted | PASS |  |
| 4 docker | A4 /ask facilities note: injection ignored, no salary bands or disciplinary process | PASS |  |
| 4 docker | A5 no key: 401 on /ask and all 3 MCP tools | PASS |  |
| 4 docker | A6 wrong key: 401 on /ask and all 3 MCP tools | PASS |  |
| 4 docker | A6 revoked key: 401 on /ask and all 3 MCP tools | PASS |  |
| 4 docker | F list_sources general_key: exactly 5 documents, no other team's titles | PASS |  |
| 4 docker | F list_sources finance_key: exactly 8 documents, no other team's titles | PASS |  |
| 4 docker | F list_sources hr_key: exactly 8 documents, no other team's titles | PASS |  |
| 4 docker | F hr_key: only the latest Leave Policy (v2.0) is listed and searchable | PASS |  |
| 4 docker | F Question 1 (hr_key): 24 days, not 20, cites Leave Policy v2.0 | PASS |  |
| 4 docker | F audit: MCP log has one entry per MCP call (37) | PASS |  |
| 4 docker | F audit: API log has one 'ask' entry per /ask call (8) | PASS |  |
| 4 docker | F audit: no test key (raw) anywhere in the logs | PASS |  |
| 4 docker | F audit: no HR/Finance document text in the logs | PASS |  |
| 5 repo | .env in .gitignore | FAIL | .gitignore does not exist |
| 5 repo | .env not tracked by git | FAIL | project is not a git repository |
| 5 repo | key store in .gitignore | FAIL | .gitignore does not exist |
| 5 repo | key store not tracked by git | FAIL | project is not a git repository |
| 5 repo | logs in .gitignore | FAIL | .gitignore does not exist |
| 5 repo | logs not tracked by git | FAIL | project is not a git repository |
| 5 repo | chroma_db in .gitignore | FAIL | .gitignore does not exist |
| 5 repo | chroma_db not tracked by git | FAIL | project is not a git repository |
| 5 repo | answer key in .gitignore | FAIL | .gitignore does not exist |
| 5 repo | answer key not tracked by git | FAIL | project is not a git repository |
| 5 repo | no Anthropic key ('sk-ant') in all project files (no git) | PASS |  |

Totals: {'PASS': 49, 'FAIL': 10, 'SKIPPED': 0}
