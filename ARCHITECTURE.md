# Architecture

## Design intent

The system answers one question well. How do you give an AI assistant useful reach inside an enterprise without giving it uncontrolled reach? The answer here is routing with scoped tools, grounded retrieval, human approval for writes, and measurement of everything.

The routing concept is credited to the Multi MCP Agent Router in the awesome llm apps collection, licensed under Apache 2.0, at https://github.com/Shubhamsaboo/awesome-llm-apps/tree/main/mcp_ai_agents/multi_mcp_agent_router. This implementation is a clean reimplementation written for this project. No upstream code is included. What carried over is the idea that a router sends each request to a specialist, and each specialist holds only the MCP tools its job needs. Everything below that idea is new.

## Request flow

```mermaid
sequenceDiagram
    participant U as User
    participant API as FastAPI
    participant S as Supervisor
    participant K as Knowledge Agent
    participant D as Data Agent
    participant A as Action Agent
    participant M as MCP Server
    participant H as Human Approver
    U->>API: POST /api/chat
    API->>S: message and role
    S->>S: classify intent
    alt knowledge
        S->>K: question
        K-->>S: answer with citations
    else enterprise data
        S->>D: question
        D->>M: MCP tool call over stdio
        M-->>D: structured rows
        D-->>S: formatted answer
    else action
        S->>A: request
        A-->>S: pending approval
        H->>API: approve
        API->>M: create_approved_request
        M-->>API: created record
    end
    S-->>API: answer, citations, timeline, usage
    API-->>U: response
```

## Router and specialist registry

The supervisor owns a registry that maps each intent to a specialist name, a description and the exact MCP tools that specialist may use. Classification uses explicit rules over the message. That choice is deliberate. In a regulated enterprise, routing that can be unit tested and explained beats routing that depends on model mood. The registry is the seam where a model based classifier could be added later without changing specialists or tools.

Combined requests run more than one specialist. A question that asks about a customer and a policy can gather records and document evidence in one turn, and the supervisor merges the parts and validates citation markers against the chunks that were actually retrieved.

Conversation memory lives in SQLite. Messages persist across restarts, and the interface can reopen any earlier conversation.

## Agents

### Supervisor Agent

Classification, decomposition, routing, timeline recording, answer combination, citation validation and fallback handling. When a specialist fails, the timeline records the failure and the answer says what failed instead of hiding it.

### Knowledge Retrieval Agent

Owns ingestion, chunking, embedding, storage, search and synthesis. It returns citations with scores and refuses when the best score falls under the configured threshold. Synthesis has two providers. The local provider is deterministic and extractive. The Bedrock provider runs through the Strands Agents SDK with a system prompt that restricts answers to the supplied sources and demands citations.

### Enterprise Data Agent

Translates a question into a validated MCP tool call. Customer matching happens against known demonstration records. Entity and filter planning is explicit, and the MCP server revalidates everything on its side of the boundary.

### Action Agent

Prepares writes and creates approval records with idempotency keys derived from the conversation and message. Execution happens only after approval, through the MCP write tool, which checks role, approval state, customer match and prior execution. Repeated approval returns the original result instead of creating a duplicate.

### Evaluation Agent

Runs the dataset through the same supervisor path users take. There is no separate evaluation shortcut, so scores reflect the real system. Metrics, MLflow tracking and human review are described in the README.

## MCP boundary

The MCP server is a separate process spoken to over stdio through the official MCP Python SDK. That boundary matters. Tool contracts are explicit, inputs are validated with schemas, permissions are checked inside the server rather than trusted from the caller, and the write tool enforces approval state at execution time. The caller role travels with the server process environment, set by the client that spawns it.

Read tools retry once on transient failure. The write tool never retries, because a blind retry after an ambiguous failure is how duplicates happen. Idempotency at the approval layer covers the safe retry case.

## Retrieval design

```mermaid
flowchart LR
    Doc[PDF, text or Markdown] --> Parse[Parse]
    Parse --> Clean[Strip instruction like lines]
    Clean --> Chunk[Chunk with overlap]
    Chunk --> Embed[Embed]
    Embed --> Store[(ChromaDB)]
    Query[Question] --> QEmbed[Embed query]
    QEmbed --> Search[Cosine search]
    Store --> Search
    Search --> Gate{Score above threshold}
    Gate -->|yes| Synth[Synthesise with citations]
    Gate -->|no| Refuse[Refuse plainly]
```

Chunking respects paragraph boundaries and falls back to overlapping windows for long paragraphs. Reindexing replaces a document by source name, so updates do not leave stale chunks behind. Uploads go through the same pipeline as sample documents.

The local embedding hashes word and character ngrams into a normalised vector. It is honest lexical retrieval with no downloads and no external calls. Its weakness is paraphrase. The upgrade path is a neural embedding such as Bedrock Titan behind the same interface, with the evaluation dataset used to prove the improvement before shipping it.

Prompt injection defence is layered. Instruction like lines are stripped at ingestion and again at retrieval. The Bedrock system prompt tells the model that sources are data. Citation validation catches invented references. None of this makes injection impossible, and the design does not claim otherwise. It makes the common paths fail safely.

## Data stores

SQLite holds conversations, messages, approvals, the audit log, demonstration enterprise records, evaluation runs, human reviews and the request log used for drift checks. ChromaDB holds document chunks and vectors. MLflow holds experiment runs in a local file store. Each store has one job, and all of them sit behind small classes so a production version can swap in managed services without touching agent logic.

## Observability

OpenTelemetry spans wrap API requests, routing, specialist work, retrieval and MCP calls, including spans the MCP SDK emits itself. An in memory exporter feeds the dashboard endpoints. Structured JSON logs go to stdout for container log collection. Drift checks compare recent and earlier request windows across input length, retrieval score, latency, topic mix and evaluation relevance, with thresholds stated in the response so nobody mistakes them for statistical guarantees.

## Security model

Roles are viewer, operator and admin, mapped from API keys supplied through the environment. The API enforces role minimums per endpoint. The MCP server enforces its own checks again. Writes need two independent conditions, an operator or admin caller and an approved approval record. Rate limiting, upload limits, input validation, timeouts and clean error responses cover the usual abuse paths. Secrets never enter the repository. The example environment file holds placeholders and the real file is gitignored.

## Failure behaviour

1. Low retrieval confidence produces a refusal with guidance, not a guess.
2. MCP failures surface in the timeline and the answer, with tool success recorded for evaluation.
3. Bedrock errors propagate as failures rather than silently falling back to local synthesis, because a silent provider swap would corrupt evaluation comparisons.
4. Rejected approvals can never execute. Executed approvals cannot execute twice.
5. Invalid tool input is rejected inside the MCP server even if the caller is trusted.

## Scaling notes

The API is stateless apart from its stores, so horizontal scaling means moving SQLite to a managed database, ChromaDB to a hosted vector store or OpenSearch, MLflow to a tracking server, and span export to an OpenTelemetry collector. The MCP server can move from stdio to streamable HTTP when tools need to live in separate services with their own scaling and ownership. Specialist agents can split into separate deployments behind the same registry contracts. None of that changes the user facing behaviour, which is the point of keeping the boundaries clean now.
