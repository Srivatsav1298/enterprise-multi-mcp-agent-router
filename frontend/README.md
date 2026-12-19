# Frontend

React and TypeScript interface for the Enterprise Multi MCP Agent Router. It talks to the FastAPI backend at the address in `VITE_API_BASE_URL`, which defaults to `http://localhost:8000`.

```bash
npm install
npm run dev
npm run build
```

The dev server runs on port 5173. Set the API key in the sidebar. The prefilled value is a local demo placeholder. Chat streams from the backend and falls back to a plain request if streaming is unavailable. Views cover chat with the agent timeline and citations, conversations, documents, approvals, evaluations with human review, and observability.
