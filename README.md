# Hybrid Journal

A local-first, FSM-driven RAG (Retrieval-Augmented Generation) engine for Obsidian-style Markdown vaults.

It watches a folder of `.md` files, semantically indexes every note with a local embedding model, and enriches each document with tags, named entities, and cross-note backlinks using a Gemini LLM — all without touching your writing until a document is fully stable.

---

## Table of Contents

1. [How It Works](#how-it-works)
2. [Prerequisites](#prerequisites)
3. [Installation](#installation)
4. [Configuration](#configuration)
5. [Usage](#usage)
6. [Service Management](#service-management)
7. [Document Lifecycle (FSM)](#document-lifecycle-fsm)
8. [Pipeline Internals](#pipeline-internals)
9. [LLM Fallback Chain](#llm-fallback-chain)
10. [What Gets Written to Your Notes](#what-gets-written-to-your-notes)
11. [Project Structure](#project-structure)
12. [Data Files](#data-files)
13. [Observability](#observability)
14. [Uninstalling](#uninstalling)
15. [Troubleshooting](#troubleshooting)

---

## How It Works

```
Write or save a .md file
         |
         v
  Watcher detects change
         |
         v
FSM: DIRTY -> STABILIZING (wait for edit silence)
         |
         v
IndexingScheduler: chunk + embed -> ChromaDB (INDEXED)
         |
         v
ReasoningScheduler: similarity search + LLM enrichment
         |   - extracts named people
         |   - assigns 2-3 stable tags
         |   - writes backlinks to related notes
         v
    REASONED (idle until next edit)
```

All state is persisted in a SQLite database. If the process is interrupted at any point, work resumes from exactly where it left off on the next start.

---

## Prerequisites

| Requirement | Notes |
|---|---|
| Python 3.10 or later | 3.10 is the tested baseline |
| Gemini API key | Free tier at [aistudio.google.com](https://aistudio.google.com/app/apikey) |
| ~2 GB disk | BGE-Large embedding model is downloaded on first run |
| macOS / Linux / Windows | All three platforms are supported |

A pyenv virtualenv (e.g. `ml-env`) is recommended. The installer automatically detects it.

---

## Installation

```bash
# Clone or download the project
cd hybrid-journal

# If using pyenv, activate your environment first
pyenv activate ml-env

# Run the installer — interactive, no flags required
python install.py
```

The installer:
1. Confirms Python 3.10+ is available.
2. Detects an active pyenv environment and reuses it if all dependencies are already installed. Creates a `.venv` and runs `pip install` otherwise.
3. Asks for your vault path and Gemini API key.
4. Writes `.env`.
5. Registers the RAG engine as a background OS service (launchd on macOS, systemd on Linux, Task Scheduler on Windows).

To skip service registration during setup:

```bash
python install.py --no-service
```

To remove the service without deleting your data:

```bash
python install.py --uninstall
```

---

## Configuration

### Environment variables (`.env`)

Copy `.env.example` to `.env` and fill in the required values. The installer does this automatically.

| Variable | Required | Description |
|---|---|---|
| `VAULT_DIR` | Yes | Absolute path to your Obsidian vault (or any folder of `.md` files) |
| `GEMINI_API_KEY` | Yes | Gemini API key |
| `PKB_DATA_DIR` | No | Override the default `data/` directory for index files |
| `LANGSMITH_TRACING` | No | Set to `true` to enable LangSmith observability |
| `LANGSMITH_API_KEY` | No | LangSmith API key |
| `LANGSMITH_PROJECT` | No | LangSmith project name |

### Engine parameters (`rag_engine/config.py`)

All tunable parameters live in `RAGConfig`. The most commonly adjusted values:

#### Embedding

| Parameter | Default | Description |
|---|---|---|
| `EMBEDDING_MODEL` | `BAAI/bge-large-en-v1.5` | Local HuggingFace model used for embedding |
| `DEVICE` | `cpu` | Set to `mps` (Apple Silicon) or `cuda` for GPU acceleration |
| `BATCH_SIZE` | `16` | Chunks processed per embedding batch |

#### Chunking

| Parameter | Default | Description |
|---|---|---|
| `CHUNK_MIN_TOKENS` | `50` | Chunks shorter than this are merged with a neighbour |
| `CHUNK_MAX_TOKENS` | `350` | Hard ceiling — chunks exceeding this are split |
| `CHUNK_TARGET_TOKENS` | `200` | Soft target for split heuristics |

#### Similarity and backlinks

| Parameter | Default | Description |
|---|---|---|
| `SIMILARITY_THRESHOLD` | `0.72` | Minimum cosine similarity before a candidate is sent to the LLM |
| `TOP_K_CANDIDATES` | `8` | Number of candidates surfaced per document |
| `BACKLINKS_HEADING` | `## Related Notes` | Section heading written into enriched documents |

#### Tagging

| Parameter | Default | Description |
|---|---|---|
| `TAG_MIN_DOCUMENTS` | `2` | A new tag is only stabilised after appearing in at least this many documents |
| `TAG_SIMILARITY_MATCH` | `0.82` | Threshold for re-using an existing tag instead of coining a new one |
| `MAX_TAGS_PER_DOC` | `8` | Maximum tags written per document |

#### FSM timing

| Parameter | Default | Description |
|---|---|---|
| `STABILIZATION_WINDOW` | `200 s` | Seconds of edit silence required before a DIRTY document advances to STABILIZING |
| `INDEXING_INTERVAL` | `30 s` | How often the indexing scheduler polls for work |
| `REASONING_INTERVAL` | `120 s` | How often the reasoning scheduler polls for work |
| `REASONING_COOLDOWN` | `600 s` | Minimum gap between two reasoning passes on the same document |
| `REASONING_BATCH_SIZE` | `1` | Minimum number of INDEXED documents before a reasoning batch starts |
| `TOKEN_BUDGET_PER_PASS` | `50 000` | Estimated token ceiling per reasoning batch — batches exceeding this are deferred |

#### Vault ignore list

Directories inside the vault that are never indexed:

```
.obsidian   attachments   templates   _templates   .trash
```

To extend this list, modify `VAULT_IGNORE_DIRS` in `config.py`.

---

## Usage

```bash
# Start the FSM watcher (normal operating mode)
python run_rag.py watch

# Re-embed every file in the vault from scratch
# Existing tag and entity registries are preserved
python run_rag.py reindex

# Embed only — no LLM calls, no file writes
python run_rag.py embed

# Ad-hoc similarity query
python run_rag.py query "how do I deal with overthinking?"
python run_rag.py query "what have I written about creativity?" --top-k 8

# Show FSM state of all tracked files
python run_rag.py status

# Filter to files in a specific state
python run_rag.py status --state REASONED
python run_rag.py status --state DIRTY
python run_rag.py status --state INDEXED
python run_rag.py status --state NEW
python run_rag.py status --state STABILIZING
python run_rag.py status --state READY_FOR_REASONING
```

Valid `--state` values: `NEW`, `DIRTY`, `STABILIZING`, `INDEXED`, `READY_FOR_REASONING`, `REASONED`.

For each file, `status` outputs its full path, last edit time, last indexed time, and last reasoned time, grouped by state.

When `watch` is started, it first bootstraps the FSM store: every `.md` file in the vault that is not yet tracked is registered and queued for indexing. Files already in a terminal state are left untouched.

---

## Service Management

`manage.py` provides a cross-platform interface to the background service installed by `install.py`.

```bash
python manage.py status     # Show whether the service is running and its PID
python manage.py start      # Start the service
python manage.py stop       # Stop the service
python manage.py restart    # Stop then start
python manage.py logs       # Tail live service logs (Ctrl-C to exit)
python manage.py uninstall  # Deregister from OS — keeps all data and .env
```

Platform details:

| Platform | Mechanism | Service name |
|---|---|---|
| macOS | launchd (`launchctl`) | `com.hybrid-journal.rag` in `~/Library/LaunchAgents/` |
| Linux | systemd user unit | `hybrid-journal.service` in `~/.config/systemd/user/` |
| Windows | Task Scheduler | `HybridJournalRAG` |

The service runs as the current user, not root. It starts automatically on login.

---

## Document Lifecycle (FSM)

Each `.md` file is individually tracked through a six-state finite state machine. State is persisted in `data/fsm_state.db` (SQLite), so the engine survives restarts cleanly.

```
NEW
 |
 | file first seen
 v
DIRTY  <-----------------------------+
 |                                   |
 | STABILIZATION_WINDOW seconds     | file modified
 | of edit silence                  |
 v                                   |
STABILIZING                         |
 |                                   |
 | content hash unchanged vs.       |
 | last reasoned version?            |
 |   yes --> REASONED (bypass)       |
 |   no  --> proceed                 |
 v
INDEXED
 |
 | reasoning guards pass
 | (batch size, cooldown,
 |  token budget)
 v
READY_FOR_REASONING
 |
 | LLM enrichment complete
 v
REASONED -----> DIRTY (on next edit)
```

State semantics:

| State | Meaning |
|---|---|
| `NEW` | File is known but has never been processed |
| `DIRTY` | File was modified since the last stable snapshot; no heavy work is permitted |
| `STABILIZING` | Edit stream has gone quiet; content hash is being evaluated |
| `INDEXED` | Vectors are up to date in ChromaDB; document is queued for reasoning |
| `READY_FOR_REASONING` | All rate-limit and budget guards have passed; LLM work may begin |
| `REASONED` | Tags, entities, and backlinks have been written for the current content version |

#### Reasoning hash guard

When reasoning completes, the engine records the SHA-256 hash of the file at that moment. On the next stabilisation cycle, if the hash of the current content matches the stored hash, the document transitions directly to `REASONED` without any LLM calls. This means correcting a typo or adding a single line does not trigger a full re-reasoning pass unless the content has meaningfully changed.

---

## Pipeline Internals

### 1. Chunker (`chunker.py`)

Splits Markdown into semantic units by respecting heading boundaries, blockquotes, and paragraph breaks. Chunks shorter than `CHUNK_MIN_TOKENS` are merged upward; chunks longer than `CHUNK_MAX_TOKENS` are split. Each chunk retains its source path and character offset for provenance.

### 2. Embedder (`embedder.py`)

Wraps `BAAI/bge-large-en-v1.5` via HuggingFace `sentence-transformers`. All embedding runs locally — no data leaves the machine during indexing. Passage chunks are prefixed with a BGE-specific instruction string to improve retrieval quality. Query strings use a separate query prefix.

### 3. Vector Store (`vector_store.py`)

Manages a ChromaDB collection (`journal_notes`) persisted to `data/chroma_db/`. Supports upsert (re-embedding an edited document replaces its previous vectors), deletion (removing a file cleans up its collection entries), and similarity search returning scored chunks.

### 4. Retriever (`retriever.py`)

Wraps the vector store for ad-hoc querying. Embeds the query string and returns the top-K chunks above `SIMILARITY_THRESHOLD`, with their source paths and similarity scores.

### 5. LLM Interface (`llm_interface.py`)

Provider-agnostic adapter built on LangChain. Current providers: Gemini (default), OpenAI, Anthropic, Ollama. Implements a `_RateLimiter` that enforces the free-tier 5 RPM cap and a fallback chain that cascades to the next model in `LLM_FALLBACK_CHAIN` on `429` or daily quota errors.

Two LLM calls are made per document reasoning pass:

- **Call 1 — Metadata**: Extracts named people and assigns 2–3 stabilised tags in a single prompt.
- **Call 2 — Backlinks**: Receives the top-K candidate chunks and decides which (if any) warrant a backlink, with a one-line reason for each accepted link.

### 6. Tag Registry (`tag_registry.py`)

Persistent registry (JSON) of all known tags. New tags proposed by the LLM must appear in at least `TAG_MIN_DOCUMENTS` documents before they are accepted. If a proposed tag is semantically close to an existing tag (cosine similarity above `TAG_SIMILARITY_MATCH`), the existing tag is reused instead of coining a duplicate.

### 7. Entity Registry (`entity_registry.py`)

Persistent registry (JSON) of all known named people. Normalises aliases (e.g. "Steve" and "Steve Jobs" resolve to the same canonical entity). Can optionally auto-create stub notes for recurring entities (`CREATE_ENTITY_NOTES = True`).

### 8. Markdown Editor (`markdown_editor.py`)

All writes to vault files go through this module. It parses and updates YAML frontmatter non-destructively (preserving all existing keys), appends or replaces the `## Related Notes` section, and uses a suppress/unsuppress pattern around `editor.save()` to prevent the watcher from re-triggering on its own writes.

### 9. Watcher (`watcher.py`)

Uses the `watchdog` library to monitor `VAULT_DIR` for `*.md` create/modify/delete events. On each event, the file is registered with the FSM store and marked as edited. The watcher only updates timestamps — all processing is delegated to the schedulers.

### 10. Schedulers (`indexing_scheduler.py`, `reasoning_scheduler.py`)

Two background threads tick independently:

- **IndexingScheduler** (every `INDEXING_INTERVAL` seconds): Picks up all `STABILIZING` documents, computes their content hash, and runs the embed pipeline for those whose content has changed. Advances state to `INDEXED`.
- **ReasoningScheduler** (every `REASONING_INTERVAL` seconds): Picks up `INDEXED` documents that pass the cooldown and token-budget guards, runs the LLM enrichment pipeline, and advances state to `REASONED`.

---

## LLM Fallback Chain

The free Gemini tier allows 5 requests per minute (RPM) and 20 requests per day (RPD) per model. The engine works around this with an automatic fallback chain:

| Priority | Model | Free RPD | Free RPM |
|---|---|---|---|
| 1 (primary) | `gemini-2.5-flash` | 20 | 5 |
| 2 | `gemini-2.5-flash-lite` | 1 500 | — |
| 3 | `gemma-3-27b-it` | 14 400 | 30 |
| 4 | `gemma-3-12b-it` | 14 400 | 30 |
| 5 | `gemma-3-4b-it` | 14 400 | 30 |
| 6 (last resort) | `gemma-3-1b-it` | 14 400 | 30 |

All models share the same `GEMINI_API_KEY`. On a `429` response the engine waits `LLM_RETRY_BASE_SEC` seconds and retries the same model up to `LLM_MAX_RETRIES` times before cascading to the next entry in the chain.

---

## What Gets Written to Your Notes

The engine modifies two sections only. Existing content is never altered.

### Frontmatter

Tags and entities are written to (or merged into) YAML frontmatter:

```yaml
---
tags: [mindfulness, second-brain, creative-process]
people: [Tiago Forte]
---
```

If frontmatter already exists, only `tags` and `people` keys are updated. All other frontmatter keys are preserved.

### Related Notes section

Backlinks are appended (or replaced) at the end of the file:

```markdown
## Related Notes
- [[Overthinking Patterns]] — shared thread on cognitive overload
- [[Creative Output Log]] — continuation of the idea framework introduced here
```

Format: `- [[Note Title]] — one-line reason`

If a previous `## Related Notes` section exists it is replaced in place, not duplicated.

---

## Project Structure

```
hybrid-journal/
  img-to-md.py              Image-to-Markdown pipeline (existing, unchanged)
  run_rag.py                RAG engine entry point
  install.py                One-time interactive installer
  manage.py                 Day-to-day service control
  requirements.txt
  .env                      Local secrets (gitignored)
  .env.example              Committed template

  rag_engine/
    config.py               All tunable parameters and paths
    fsm_state.py            FSM state enum, action allowlist, transition table
    fsm_store.py            SQLite persistence for per-document FSM state
    watcher.py              watchdog filesystem event handler
    indexing_scheduler.py   Background thread: STABILIZING -> INDEXED
    reasoning_scheduler.py  Background thread: INDEXED -> REASONED
    orchestrator.py         Coordinates the full enrichment pipeline
    chunker.py              Semantic Markdown chunker
    embedder.py             BGE-Large embedding wrapper
    vector_store.py         ChromaDB manager (upsert, delete, search)
    retriever.py            Ad-hoc similarity query interface
    llm_interface.py        Provider-agnostic LLM adapter + rate limiter
    prompts.py              All LLM prompt templates
    tag_registry.py         Stable tag system with similarity matching
    entity_registry.py      Named-entity registry with alias resolution
    backlink_engine.py      Backlink candidate selection and LLM judgment
    markdown_editor.py      Safe frontmatter and section writer
    logger.py               Mutation log + Python logging setup

  deploy/
    hybrid-journal.plist.template    macOS LaunchAgent template
    hybrid-journal.service.template  Linux systemd user unit template
    start_service.bat                Windows wrapper script

  data/                     Generated at runtime (gitignored)
    chroma_db/              ChromaDB persisted vectors
    fsm_state.db            SQLite FSM state database
    tag_registry.json       Stable tag registry
    entity_registry.json    Entity and alias map
    mutation_log.jsonl      Append-only audit trail of all vault mutations
    rag_engine.log          Rotating engine log file
    service.stderr.log      Background service stderr output

  journal_vault/            Example vault (replace with your own path via VAULT_DIR)
    entries/
    attachments/
```

---

## Data Files

| File | Format | Purpose |
|---|---|---|
| `data/fsm_state.db` | SQLite | Per-document state, timestamps, content hashes |
| `data/chroma_db/` | ChromaDB | Dense vector index of all note chunks |
| `data/tag_registry.json` | JSON | Stable tag vocabulary and document counts |
| `data/entity_registry.json` | JSON | Named-entity canonical forms and aliases |
| `data/mutation_log.jsonl` | JSONL | Append-only log of every frontmatter and backlink write |
| `data/rag_engine.log` | Text | Rotating engine log (debug/info/warning) |

All data files are gitignored. Deleting `data/chroma_db/` and running `python run_rag.py reindex` fully rebuilds the vector index. Tag and entity registries survive a reindex.

---

## Observability

The engine supports [LangSmith](https://smith.langchain.com/) tracing for LLM call inspection. To enable it, add to `.env`:

```dotenv
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=lsv2_pt_...
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_PROJECT=hybrid-journal
```

Each reasoning pass creates a named run in LangSmith with the document title, both LLM calls, full prompts, and token counts. A free LangSmith account is sufficient for personal use.

To disable tracing entirely (default), set `LANGSMITH_TRACING=false` or leave the `LANGSMITH_API_KEY` unset.

---

## Uninstalling

To remove the OS service while preserving all indexed data and your `.env`:

```bash
python manage.py uninstall
# or
python install.py --uninstall
```

To also remove all generated data:

```bash
python manage.py uninstall
rm -rf data/
```

The vault itself is never modified by the uninstall process.

---

## Troubleshooting

**Service does not start after install**

Check the service log:

```bash
python manage.py logs
# or directly:
cat data/service.stderr.log
```

The most common cause is a missing or incorrect `VAULT_DIR` in `.env`.

**`VAULT_DIR is not set` error**

The engine requires `VAULT_DIR` to be set before it can start. Confirm the value in `.env` is the absolute path to a directory that exists:

```bash
grep VAULT_DIR .env
ls "$(grep VAULT_DIR .env | cut -d= -f2)"
```

**`pip install` used the wrong Python**

If the install was interrupted or a system Python was used instead of your pyenv environment, delete the broken venv and re-run:

```bash
rm -rf .venv
pyenv activate ml-env
python install.py
```

The installer detects an active pyenv environment and skips venv creation if all dependencies are already installed.

**Embedding model not downloaded**

The BGE-Large model (~1.3 GB) is downloaded from HuggingFace on first use. It requires an internet connection during that first run. Subsequent runs use the cached model from `~/.cache/huggingface/`.

**Notes are not being processed**

1. Confirm the watcher is running: `python manage.py status`
2. Check that the file is inside `VAULT_DIR` and not in an ignored directory (`.obsidian`, `attachments`, `templates`, etc.)
3. Wait for `STABILIZATION_WINDOW` (200 seconds by default) after the last edit before indexing begins.
4. Inspect FSM state for all files:
   ```bash
   python run_rag.py status
   ```
   Or filter to a specific state to narrow down stuck files:
   ```bash
   python run_rag.py status --state DIRTY
   python run_rag.py status --state STABILIZING
   python run_rag.py status --state INDEXED
   ```

**LLM rate limit errors**

With the free Gemini tier, the engine may slow down on large vaults during initial reasoning. The fallback chain automatically cascades to higher-quota models. If all models are exhausted, reasoning is deferred to the next `REASONING_INTERVAL` tick. No data is lost.

To reduce LLM pressure, increase `REASONING_COOLDOWN` or `TOKEN_BUDGET_PER_PASS` in `config.py`.
