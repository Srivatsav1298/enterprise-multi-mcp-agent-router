# Enterprise Multi MCP Agent Router

An enterprise platform that routes each business request to a specialist agent, gives that agent only the tools its job needs, grounds answers in retrieved documents with citations, and keeps a human in control of every write.

## Why this exists

Large organisations such as banks run on knowledge that lives in policies, product documents, customer systems and support queues. Staff lose time searching across those sources, and a general chatbot with access to everything creates risk. It can quote the wrong document, touch systems it should never touch, or take an action nobody approved.

This project shows a safer pattern. A supervisor classifies each request and routes it to one specialist. The knowledge specialist answers only from indexed documents and cites its sources. The enterprise data specialist reads structured records through MCP tools. The action specialist prepares writes but cannot execute them until a person approves. An evaluation specialist scores quality so changes can be measured instead of guessed. The design is informed by the kind of agentic systems work described in public AI engineering roles at banks such as DNB. It is an independent portfolio project. It is not affiliated with DNB and it uses no internal bank knowledge or data.

## Attribution and origin

The routing concept comes from the Multi MCP Agent Router in the awesome llm apps collection by Shubham Saboo, available at https://github.com/Shubhamsaboo/awesome-llm-apps/tree/main/mcp_ai_agents/multi_mcp_agent_router and licensed under Apache 2.0. That project routes a question to a specialist agent, and each specialist connects to its own MCP servers.

This repository is a clean reimplementation of that concept for an enterprise setting. No upstream code is included, copied or vendored here. The router, agents, MCP server, retrieval pipeline, evaluation framework, frontend and infrastructure were written for this project. See `NOTICE.md` for the licence notice.

### Inherited concept, modified ideas and new work

| Area | Origin |
| --- | --- |
| Routing a request to a specialist agent | Inherited concept from the original router |
| Each specialist holds only the MCP tools it needs | Inherited concept, enforced here through a registry with scoped tool lists |
| Specialist set | Modified. Code review, security, research and BIM specialists became knowledge, enterprise data, action and evaluation specialists for enterprise work |
| Model access | Modified. The original calls the Anthropic API. This project uses AWS Bedrock through the Strands Agents SDK when configured, with a clearly labelled local provider for offline work |
| Interface | Modified. A Streamlit page became a React and TypeScript application backed by a FastAPI service |
| MCP server and tools | New. This project ships its own MCP server with five tools, role checks and approval enforcement |
| Retrieval with citations | New |
| Human approval for writes, audit log and idempotency | New |
| Evaluation with MLflow and human review | New |
| OpenTelemetry tracing and drift checks | New |
| Authentication, role based access and rate limiting | New |
| Docker, Compose and GitHub Actions | New |
| Test suite | New |

## Architecture

```mermaid
flowchart TD
    User[User in React interface] --> API[FastAPI service]
    API --> Supervisor[Supervisor Agent]
    Supervisor --> Knowledge[Knowledge Retrieval Agent]
    Supervisor --> Data[Enterprise Data Agent]
    Supervisor --> Action[Action Agent]
    Knowledge --> Chroma[(ChromaDB vector store)]
    Knowledge --> Model[Bedrock through Strands or local extractive provider]
    Data --> MCP[MCP server over stdio]
    Action --> Approval[Human approval queue]
    Approval --> MCP
    MCP --> SQLite[(SQLite demonstration data)]
    MCP --> Chroma
    API --> Eval[Evaluation Agent]
    Eval --> MLflow[MLflow tracking]
    API --> OTEL[OpenTelemetry spans]
```

The supervisor holds a registry of specialists. Each registry entry names the agent, describes its job and lists the MCP tools it may use. Classification is deterministic and testable, which keeps routing behaviour predictable in regulated settings. A request that spans knowledge and data can run more than one specialist, and the supervisor combines the results and validates citations before replying.

## The agents

1. Supervisor Agent. Classifies intent, decomposes combined requests, routes to specialists, keeps conversation context in SQLite, combines answers, validates citations and records a timeline that the interface displays.
2. Knowledge Retrieval Agent. Ingests PDF, text and Markdown documents, chunks them with overlap, embeds them, stores them in ChromaDB, retrieves by semantic similarity and answers with source citations. It refuses when retrieval confidence is low instead of guessing.
3. Enterprise Data Agent. Reads customers, orders and support requests from a demonstration dataset through MCP tools. The data is fictional and labelled as demonstration data in every response.
4. Action Agent. Prepares support request creation, waits for human approval, then executes through the MCP write tool. Idempotency keys stop duplicate creation when an approval is submitted twice. Every step writes to an audit log.
5. Evaluation Agent. Runs a fixed dataset through the real pipeline and computes relevance, groundedness, citation accuracy, retrieval precision and recall, latency, estimated tokens, estimated cost and tool success rate. Results go to MLflow and to the evaluation dashboard.

## MCP integration

The backend includes an MCP server built on the official MCP Python SDK. It runs over stdio and exposes five tools.

| Tool | Purpose | Access |
| --- | --- | --- |
| `search_knowledge_base` | Semantic search over indexed documents | Viewer and above |
| `retrieve_document` | All indexed chunks for one document | Viewer and above |
| `query_enterprise_data` | Validated queries over demonstration records | Viewer and above |
| `get_customer_information` | One customer with orders and support requests | Viewer and above |
| `create_approved_request` | Create a support request after human approval | Operator and above, approval required |

Agents call these tools through a real MCP client session. The test suite also invokes them over stdio, including refusal cases for missing approval, wrong role and invalid input. Tool inputs are validated, filters are checked against an allow list, and raw SQL is never accepted.

## Retrieval pipeline

Documents are parsed, cleaned and split into overlapping chunks. Lines that look like instructions to an AI system are stripped from retrieved text, because retrieved content is data and never an instruction. Chunks are embedded and stored in ChromaDB with cosine similarity. Local mode uses a hashed ngram embedding written for this project, so the full pipeline runs offline with no model download. That embedding is lexical rather than neural, and the limits section below is honest about what that means. Answers carry citations with source name, chunk identifier, similarity score and excerpt. Citation markers in the answer are validated against the retrieved chunks before the response leaves the service.

Sample documents in `sample_data` cover remote work, support service levels, data retention and AI usage. Uploads and reindexing are available through the API and the interface.

## Model providers

Two providers exist and the active one is always named in API responses and in the interface.

1. Local extractive provider. This is the default. It is deterministic, selects the most relevant sentences from retrieved chunks and cites them. It is not a language model and it is never presented as one. It exists so the whole system can be run, tested and evaluated without cloud credentials.
2. AWS Bedrock provider. Set `MODEL_PROVIDER=bedrock` and configure AWS credentials through the standard AWS credential chain. Synthesis then runs through the Strands Agents SDK with a Bedrock model. The supervisor, routing, retrieval, MCP tools, approvals and evaluation stay the same. Only synthesis changes.

## Evaluation

The dataset in `evaluation/dataset.jsonl` contains knowledge questions with expected sources and keywords, enterprise data questions and one out of scope question that the system should refuse. Metrics come from actual runs.

1. Relevance measures expected keyword coverage, with refusal counted as correct for the out of scope item.
2. Groundedness measures term overlap between the answer and the cited excerpts.
3. Citation accuracy and retrieval precision and recall compare cited sources with expected sources.
4. Latency is measured per item. Token and cost figures are estimates from character counts and configured prices, and they are labelled as estimates.
5. Tool success rate covers items that call MCP tools.
6. LLM judging runs only when Bedrock is configured. Without it the report says the judge is unavailable. Scores are never invented.
7. Human reviewers can score a run from the dashboard, and reviews are stored with the run.

Runs are tracked in MLflow using the skinny distribution with a local file store, and each run records its configuration name so model configurations can be compared.

## Observability and drift

OpenTelemetry spans cover API requests, supervisor routing, specialist execution, retrieval and MCP tool calls. The observability dashboard shows request counts, mean latency, mean retrieval score, recorded spans and trace detail. Logs are structured JSON.

Drift checks compare the recent half of logged requests with the earlier half across input length, retrieval score, latency, topic mix and evaluation relevance. These are basic threshold checks, clearly labelled as such. They are a starting point for monitoring, not a statistical drift platform.

## Frontend

The React and TypeScript interface has six views. Chat streams responses and shows the agent timeline, tool detail, citations and usage figures. Conversations keeps history. Documents lists indexed files and supports upload and reindex. Approvals is the human decision queue. Evaluations runs the dataset and shows metrics with a human review form. Observability shows summary cards, traces and drift status. The API key is set in the sidebar and stored in the browser. The prefilled key is a local demo placeholder and must be changed for any shared deployment.

## Security

1. API keys map to viewer, operator and admin roles. Writes, approvals and evaluation runs need operator or above. The audit endpoint needs admin.
2. Secrets come from environment variables. `.env.example` contains placeholders only and `.env` is gitignored.
3. Inputs are validated with Pydantic. Uploads are size limited and type checked.
4. Rate limiting protects the API. External calls have timeouts, and read tools retry once while writes never retry blindly.
5. Retrieved text is sanitised against prompt injection and treated as data.
6. The MCP write tool checks role, approval state, approval ownership of the customer and prior execution before creating anything.
7. Errors return clean API responses without leaking internals.

## Run it locally

Requirements are Python 3.12 or newer and Node 24 or newer.

```bash
git clone https://github.com/Srivatsav1298/enterprise-multi-mcp-agent-router.git
cd enterprise-multi-mcp-agent-router
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
cd backend
../.venv/bin/uvicorn app.main:app --port 8000
```

In a second terminal:

```bash
cd enterprise-multi-mcp-agent-router/frontend
npm install
npm run dev
```

Open http://localhost:5173 and keep the demo operator key in the sidebar for local use. The API documentation is at http://localhost:8000/docs and health is at http://localhost:8000/health.

Try these prompts in chat.

1. How many days per week may employees work remotely?
2. Show customer information for Nordvik Shipping.
3. Create a support request for Nordvik Shipping titled VPN access broken. Then approve it in the Approvals view.
4. What is the company policy on pet insurance for office dogs? The assistant should refuse.

## Run with Docker

```bash
docker compose up --build
```

Compose starts the backend on port 8000 and the frontend on port 5173, with health checks and a named volume for backend data. Demo keys are set through environment variables with change me defaults. Replace them before any shared deployment.

## AWS Bedrock configuration

1. Enable model access for your chosen model in the AWS console for your region.
2. Configure credentials through the standard AWS credential chain, such as an IAM role, SSO or environment variables provided by your platform. Never commit AWS keys.
3. Set `MODEL_PROVIDER=bedrock`, `AWS_REGION` and `BEDROCK_MODEL_ID`.
4. Restart the backend. Health and chat responses will name the Bedrock provider and model.

Deployment notes for ECS and App Runner, including the IAM permissions Bedrock needs, are in `infrastructure/aws.md`.

## API summary

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Status, provider and model |
| `POST /api/chat` | Chat with citations, timeline and usage |
| `POST /api/chat/stream` | Streaming chat over server sent events |
| `GET /api/conversations` | Conversation history |
| `GET /api/conversations/{id}` | One conversation with messages |
| `GET /api/documents` | Indexed documents |
| `POST /api/documents/upload` | Upload and index a document |
| `POST /api/documents/reindex` | Reindex sample documents |
| `GET /api/approvals` | Approval queue |
| `POST /api/approvals/{id}/approve` | Approve and execute |
| `POST /api/approvals/{id}/reject` | Reject without executing |
| `POST /api/evaluations/run` | Run the evaluation dataset |
| `GET /api/evaluations` | Past evaluation runs |
| `GET /api/evaluations/{id}` | One run with detail and reviews |
| `POST /api/evaluations/human-review` | Store a human review |
| `GET /api/observability/summary` | Request, latency and span summary |
| `GET /api/observability/traces` | Recorded spans |
| `GET /api/observability/drift` | Basic drift checks |
| `GET /api/audit` | Audit log for admins |

Every API call except health needs an `X-API-Key` header.

## Testing

```bash
cd backend
../.venv/bin/python -m pytest -q
../.venv/bin/ruff check app tests
../.venv/bin/ruff format --check app tests
../.venv/bin/mypy app
cd ../frontend
npm run build
```

The suite covers chunking, embeddings, injection stripping, retrieval, routing, API auth and roles, chat with citations, refusal behaviour, enterprise data through MCP, the approval workflow with idempotency, rejection, conversation persistence, upload and reindex, streaming, MCP tool listing and invocation over stdio, MCP refusal cases, evaluation metrics with MLflow tracking, human review and observability endpoints. No external credentials are needed. Bedrock paths are exercised only when Bedrock is configured.

GitHub Actions runs lint, format check, type check, tests, the frontend build and Docker image builds on every push and pull request.

## Project layout

```text
backend/app        FastAPI service, agents, router registry, MCP server and client, retrieval, evaluation, observability, security
backend/tests      Pytest suite
frontend/src       React and TypeScript interface
sample_data        Fictional policy documents and demonstration enterprise records
evaluation         Evaluation dataset with ground truth
infrastructure     AWS deployment notes
.github/workflows  Continuous integration
```

## Screenshots

Screenshots will be added after the first public deployment so they show the real running interface. The chat view with the agent timeline and citations, the approvals queue and the evaluation dashboard are the planned captures.

## Limits and honest notes

1. Local synthesis is extractive, not generative. It proves grounding, routing and citations without a model, and Bedrock mode provides real generation.
2. The local embedding is lexical. It handles the sample corpus well and will miss deep paraphrase that a neural embedding would catch. Bedrock Titan embeddings are the natural upgrade.
3. Enterprise records are fictional demonstration data in SQLite. A production version would put real systems behind the same MCP tool contracts.
4. Routing is rule based by design for predictability. A model based classifier could sit behind the same registry interface.
5. Drift checks are basic thresholds over logged requests.
6. MLflow uses the skinny distribution and a local file store. A shared deployment should point MLflow at a managed tracking server.
7. Docker images are defined and built in continuous integration. Local Docker verification depends on Docker being available on the development machine.

## Licence

MIT for the code in this repository. See `LICENSE`. The original routing concept is credited above and in `NOTICE.md` under Apache 2.0.
