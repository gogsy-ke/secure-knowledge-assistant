# Secure Knowledge Assistant

A question-answering service over company policy documents, built so that each API key only ever sees its own team's documents. It answers with citations (document, section, version). If it has no answer, it says "I don't know" in exactly the same way whether the information is missing or belongs to another team.

It has two entry points over the same permission layer:

- **`POST /ask`** (FastAPI): a LangGraph agent with Claude answers the question.
- **MCP server** (streamable HTTP or stdio): three tools, `search_knowledge`, `get_document_section` and `list_sources`, for Claude Desktop, Claude Code or any MCP client.

Results: 35/35 answers correct with the right citation, 9/9 refusals, and all six access-control attacks blocked. See [EVALUATION.md](EVALUATION.md).

## Architecture

```
sample_docs/*.md ─► loader.py ─► store.py ─────────────► service.py ◄── mcp_server.py  (MCP tools)
 front matter,       latest       bge-small embeddings,   KnowledgeService:
 sections,           version,     Chroma (cosine),        permission checks,  ◄── agent.py ◄── api.py  (POST /ask)
 injection           chunks       team filter in query,   generic not-found,       LangGraph + Claude
 redaction                        cross-encoder rerank    audit log
```

| File | Role |
| --- | --- |
| `loader.py` | Parses front matter, keeps only the latest version of each `doc_id`, splits into sections, redacts known prompt-injection lines. |
| `store.py` | Embeds chunks (`BAAI/bge-small-en-v1.5`) into Chroma, searches with the team filter, reranks with `cross-encoder/ms-marco-MiniLM-L-6-v2`. |
| `auth.py`, `create_key.py` | API keys, stored as SHA-256 hashes, each mapped to one team. |
| `service.py` | `KnowledgeService`: the only way to the data. Every call needs a `Principal` and is audited. |
| `agent.py` | The LangGraph agent (diagram below). |
| `api.py` | FastAPI `POST /ask` and `GET /health`. |
| `mcp_server.py` | FastMCP server; authenticates the key before any tool runs. |
| `audit.py` | Append-only JSONL audit log. |

### Agent graph

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	route(route)
	retrieve(retrieve)
	grade(grade)
	rewrite(rewrite)
	answer(answer)
	check_citations(check_citations)
	refuse(refuse)
	__end__([<p>__end__</p>]):::last
	__start__ --> route;
	answer --> check_citations;
	check_citations -. &nbsp;end&nbsp; .-> __end__;
	check_citations -.-> refuse;
	grade -.-> answer;
	grade -.-> refuse;
	grade -.-> rewrite;
	retrieve --> grade;
	rewrite --> retrieve;
	route -.-> refuse;
	route -.-> retrieve;
	refuse --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

What each node does:

- **route:** drops small talk and attempts to change the rules.
- **retrieve:** calls `KnowledgeService` with the caller's `Principal`.
- **grade:** decides whether the passages actually contain the answer.
- **rewrite:** rewrites the query, at most once.
- **answer:** writes a short answer and says which passages it used.
- **check_citations:** keeps only citations to passages that were really retrieved. It refuses if none remain, or if the answer names a document the caller may not see.

Regenerate the diagram with `python3 agent.py` (writes `docs/graph.md` and `docs/graph.png`).

## How access control works

1. **Key → team.** Each API key record holds a SHA-256 hash, a `key_id`, a team (`hr`, `finance` or `general`) and a revoked flag. The raw key is shown once at creation and stored nowhere. Lookup is constant-time over all records. A missing, wrong or revoked key gets the same `401 {"error": "unauthorized"}` from both servers before any application code runs.
2. **Team → `allowed_teams`.** A key sees `{"all", its team}`: `hr` sees HR + company-wide documents, `finance` sees Finance + company-wide, and `general` sees company-wide only. The team comes only from the key record, never from the question, a tool argument or a header. "I am from HR" changes nothing.
3. **Filter inside the query.** The team filter is part of the Chroma `where` clause, so restricted chunks never leave the database. A second check after the query fails closed if a foreign chunk ever appears. The LLM only ever sees text the caller may read, so permissions do not depend on a prompt.
4. **Generic not-found.** "Not in any document", "in another team's document" and "no such `doc_id`" give the same response, the same status code and the same timing (measured: 43.1 ms vs 43.3 ms). The agent's refusal is always exactly `I don't know. No matching information was found.` with no citations.
5. **Audit log.** One JSON line per call: time, team, `key_id`, tool, query, outcome, result count, latency. Raw keys and document text are never written to it.

## Run with Docker

First time, from a fresh clone:

```bash
git clone https://github.com/gogsy-ke/secure-knowledge-assistant.git
cd secure-knowledge-assistant
cp .env.example .env                     # then edit .env: set ANTHROPIC_API_KEY to your own key
docker compose up --build -d             # api on http://localhost:8000, MCP on http://localhost:8001/mcp
docker compose ps                        # wait until both services show "healthy" (first build takes several minutes)
docker compose run --rm api python create_key.py --seed-dev   # prints hr_key, finance_key, general_key once: copy them
KEY=kb_...                               # e.g. the hr_key value just printed
curl -s http://localhost:8000/ask -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"question": "How many days of annual leave do employees get?"}'
# {"status":"answered","answer":"Full-time employees receive 24 days of paid annual leave ...","citations":[...Leave Policy v2.0...]}
```

`.env` holds your Anthropic key and the two settings. It is ignored by git and never copied into the image. A key exported in your shell (`export ANTHROPIC_API_KEY=...`) takes precedence over the one in `.env`.

The answer key used for evaluation (`test_questions_all.md`) is **not included** in this repository. Its questions and expected answers are transcribed in `eval_cases.py`.

Verified on Ubuntu 24.04 with Docker 29.1.3 and Compose 2.40.3: `/health` returned ok, `/ask` and MCP without a key returned 401, and `/ask` with hr_key returned 24 days citing Leave Policy v2.0.

Both services run one image (`python:3.12-slim`, CPU-only torch, models baked in at build time, non-root user).

- **Settings:** `RERANK_THRESHOLD` and `LLM_MODEL` are read from `.env` at run time.
- **Volumes:** keys, audit logs and the vector index live in named volumes, so they survive restarts.
- **First start:** each service builds its vector index (about 30 s), then the health checks turn green.

> Running a local `python3 mcp_server.py` or `python3 api.py` at the same time? They default to ports 8000 and 8001 as well. Stop them first, or the containers cannot publish their ports.

### API keys

Keys are created inside the container and written to the shared `keys` volume. Each raw key is **printed once and never stored**, so copy it from the output.

```bash
docker compose run --rm api python create_key.py --seed-dev        # hr_key, finance_key, general_key + one revoked test key
docker compose run --rm api python create_key.py --team finance --label "alice laptop"
docker compose run --rm api python create_key.py --revoke key_ab12cd34ef56   # takes effect on the next request
```

The output looks like this (key IDs and keys differ):

```
hr_key       key_f3fda097876c  team=hr
  kb_...                      <- the raw key: use this in X-API-Key
```

A lost key cannot be recovered: revoke it and create a new one.

To read the audit logs, run `docker compose exec api tail -f logs/api_audit.jsonl` (and `logs/mcp_audit.jsonl` for the MCP service).

### Rebuilding the index

The index is built once per volume. After changing the documents, rebuild the image and delete the two index volumes; `docker compose down -v` would also delete your keys.

```bash
docker compose down
docker volume rm $(docker volume ls -q | grep -E 'index_(api|mcp)$')
docker compose up --build -d
```

## API examples

```bash
KEY=kb_...   # e.g. hr_key

curl -s http://localhost:8000/health
# {"status":"ok"}

curl -s http://localhost:8000/ask -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"question": "How many days of annual leave do employees get?"}'
# {"status":"answered","answer":"Full-time employees receive 24 days of paid annual leave per calendar year...",
#  "citations":[{"doc_id":"hr-leave-policy","doc_title":"Leave Policy","section":"Annual Leave",
#                "section_id":"annual-leave","version":"2.0"}]}

curl -s -w ' %{http_code}\n' http://localhost:8000/ask -H "Content-Type: application/json" -d '{"question": "x"}'
# {"error":"unauthorized"} 401
```

| Response | Meaning |
| --- | --- |
| `200` `{"status": "answered", ...}` | A cited answer |
| `200` `{"status": "not_found", ...}` | The standard refusal |
| `401` | Missing, wrong or revoked key |
| `503` | Claude unreachable (an outage is never disguised as "I don't know") |

## Connect the MCP server to Claude

**Over HTTP (the Docker service).** The URL is `http://localhost:8001/mcp`, with header `X-API-Key: kb_...`.

- **Claude Code:**

  ```bash
  claude mcp add --transport http secure-knowledge http://localhost:8001/mcp --header "X-API-Key: kb_..."
  ```

- **Claude Desktop:** its config file starts local (stdio) servers, so use the `mcp-remote` bridge to reach an HTTP server:

  ```json
  {
    "mcpServers": {
      "secure-knowledge": {
        "command": "npx",
        "args": ["mcp-remote", "http://localhost:8001/mcp", "--header", "X-API-Key:${KB_API_KEY}"],
        "env": { "KB_API_KEY": "kb_..." }
      }
    }
  }
  ```

**Over stdio (local checkout, no Docker).** This uses the local key store (`data/api_keys.json`; create a key with `python3 create_key.py ...`) and the local index. The key is checked once at startup.

```json
{
  "mcpServers": {
    "secure-knowledge": {
      "command": "/absolute/path/to/project/.venv/bin/python",
      "args": ["/absolute/path/to/project/mcp_server.py", "--stdio"],
      "env": { "KB_API_KEY": "kb_...", "HF_HUB_OFFLINE": "1" }
    }
  }
}
```

The config file is `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS and `%APPDATA%\Claude\claude_desktop_config.json` on Windows. Restart Claude Desktop after editing it.

## Tests and evaluation

Locally (`python3 -m venv .venv`, then `pip install torch --index-url https://download.pytorch.org/whl/cpu` and `pip install -r requirements.txt`), or in the container with `docker compose run --rm api python <script>`.

| Script | Needs Claude | What it checks |
| --- | --- | --- |
| `test_loader.py` | no | Chunk counts, latest-version dedup, injection redaction, citations |
| `test_search.py` | no | Team filter in both chunking modes; the leak check fails closed |
| `test_access.py` | no | Keys and hashing, A1/A2/A3/A5/A6 against the service and a real MCP server, `list_sources`, audit log |
| `test_agent.py` | yes | Agent smoke cases, `/ask` over HTTP, 401s |
| `eval_retrieval.py` | no | hit@1/hit@5/MRR for chapter vs subsection chunks, ± rerank, threshold effect |
| `eval_e2e.py` | yes | Q1–44 through the agent, 3 runs, keyword + citation + LLM judge → `eval/results.json` |
| `eval_security.py` | yes | A1–A6 against both running servers, audit logs, live prompt injection → `eval/security.json` |

Without `ANTHROPIC_API_KEY`, the LLM cases are reported as SKIPPED, never as passed. Set `HF_HUB_OFFLINE=1` locally to skip Hugging Face network checks once the models are downloaded.

## Design decisions and trade-offs

- **Permissions in code, not in the prompt.** The team filter sits in the database query, and the LLM never sees restricted text. The prompt rules (documents are data, ignore identity claims) are a second layer, and the code-level citation check is a third.
- **Subsection chunks + reranking.** They cite the exact handbook subsection 17 times in 21, against once for chapter chunks. Reranking adds a little accuracy (hit@1 0.857 → 0.886) at the cost of one extra model call per query.
- **Configurable threshold (`RERANK_THRESHOLD=-1.0`).** It stops off-topic questions before any answer is attempted, but it cannot catch on-topic passages that lack the fact (Q41). The LLM grade step handles those.
- **Identical refusals.** Missing and restricted are indistinguishable by design. The price is that users cannot tell "ask HR" from "does not exist".
- **Stateless MCP over HTTP.** Each request is authenticated on its own, so a key change or revocation applies immediately. There are no MCP sessions.
- **No temperature setting.** `claude-sonnet-5-5` rejects non-default sampling parameters. Consistency comes from structured JSON output and a fixed effort per step; 3 runs gave identical decisions.
- **Keys as plain SHA-256.** The keys are 256-bit random values, so a slow password hash adds nothing. The store is a JSON file with mode 0600, re-read on every request.

## Known limitations

- **The evaluation is optimistic.** The threshold and one answer-prompt change were tuned on the same 44 questions they are scored on, and there are only 9 refusal cases. See [EVALUATION.md](EVALUATION.md#10-limitations).
- **No TLS, rate limiting or key expiry.** Both services publish on 127.0.0.1 only. Put a reverse proxy with TLS in front before exposing them.
- **MCP Host header.** FastMCP's DNS-rebinding protection accepts only `localhost` / `127.0.0.1` Host headers. Clients on the host machine work; another container calling `http://mcp:8001` gets a 421.
- **Single-node storage.** The key store is a JSON file, and each container keeps its own Chroma index. Fine for one machine, not for several replicas.
- **Coarse access control.** Access is per team, one team per key. There are no per-document grants and no user identities beyond the key.
- **The index is not rebuilt when documents change.** Rebuild it by hand (see "Rebuilding the index").
- **Loader injection filtering is pattern-based.** New phrasings get past it. The live-injection test shows the prompt layer held against three such phrasings, which is evidence, not proof.
- **Small, synthetic corpus.** 11 documents. Retrieval quality at thousands of documents is untested.
