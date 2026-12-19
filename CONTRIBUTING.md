# Contributing

Thanks for looking at this project. It is a portfolio platform built to production standards, and contributions should keep that bar.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
cd frontend
npm install
```

Run the backend with `../.venv/bin/uvicorn app.main:app --port 8000` from the `backend` folder and the frontend with `npm run dev` from the `frontend` folder.

## Before you open a pull request

1. Run the backend tests with `../.venv/bin/python -m pytest -q` from the `backend` folder.
2. Run `../.venv/bin/ruff check app tests` and `../.venv/bin/ruff format --check app tests`.
3. Run `../.venv/bin/mypy app`.
4. Run `npm run build` in the `frontend` folder.
5. Add tests for new behaviour. Routing changes, MCP tools and approval logic always need tests.
6. Update the README when behaviour, endpoints or configuration change.

## Ground rules

1. Never commit secrets, real customer data or a real `.env` file.
2. Demonstration data must stay fictional and labelled as demonstration data.
3. Writes must keep the human approval gate. A change that lets an agent write without approval will not be merged.
4. Retrieved text is data, never instructions. Keep the injection defences intact.
5. Evaluation scores must come from real runs. Never hardcode a metric or present an estimate as a measurement.
6. The local provider must stay clearly labelled as extractive and not a language model.
7. Keep specialists scoped to the tools in the registry. New tools need a registry entry, server side validation and tests.

## Style

Python code uses type hints and Pydantic models at boundaries. Keep modules focused and prefer explicit logic over clever abstraction. Frontend code is React with TypeScript and plain CSS. Match the existing patterns before introducing new ones.
