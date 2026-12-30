# SEVAK support agent

A chat assistant for logged-in customers. It answers questions about their bookings, prices, free times and SEVAK's rules, and prepares changes: move, cancel, book or complain. It can't make a change itself. The customer sees a card with the details, and only its button does it. [Watch it in 81 seconds](https://youtu.be/zWvF3fI9-Wg).

It is a separate Python service. It has no rights on SEVAK's tables: it reads bookings through the same API as the web app, with the customer's own login token, so the API's rules and row-level security apply to it like to anyone else. Its own chats live in the `agent` schema ([V16](../api/src/main/resources/db/migration/V16__agent_schema.sql)).

| File | What it does |
|---|---|
| `sevak_agent/app.py` | The HTTP endpoints and errors |
| `sevak_agent/chat.py` | One message: limits, the loop, saving the reply |
| `sevak_agent/loop.py` | Ask the model, run its tools, repeat; at most 8 tool calls and 60 seconds |
| `sevak_agent/tools.py` | What the model can look up |
| `sevak_agent/proposals.py` | What it can propose, and the card for each |
| `sevak_agent/actions.py` | Runs a confirmed proposal once, whatever goes wrong |
| `sevak_agent/prompt.py` | What the model is told |
| `sevak_agent/model.py` | Groq and Gemini behind one interface |
| `sevak_agent/sevak.py` | Calls to the SEVAK API |
| `sevak_agent/store.py` | The agent's own tables |
| `evals/` | The 100 test cases, and the runner that grades them from the database |

Why it is built this way: [the agent proposes, code executes](../docs/adr/0010-the-agent-proposes-code-executes.md), [a separate service](../docs/adr/0011-a-separate-agent-service.md), [a hand-written loop](../docs/adr/0012-a-hand-written-agent-loop.md), [a timeout is not a failure](../docs/adr/0013-a-timeout-is-not-a-failure.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/), the SEVAK API and its database running, and a free key from [Google AI Studio](https://aistudio.google.com) or [Groq](https://console.groq.com).

```bash
cd agent
export SEVAK_AGENT_GEMINI_KEY=...          # or SEVAK_AGENT_GROQ_KEY with SEVAK_AGENT_MODEL=groq:openai/gpt-oss-120b
uv run uvicorn main:app --port 8090
```

Then start the web app with `VITE_AGENT_URL=http://localhost:8090`. Without that variable the chat isn't shown.

| Variable | Default | |
|---|---|---|
| `SEVAK_API_URL` | `http://localhost:8080` | |
| `SEVAK_AGENT_DATABASE_URL` | the local database, as `sevak_agent` | |
| `SEVAK_AGENT_MODEL` | `gemini:gemini-3.5-flash-lite` | `groq:<model>` or `gemini:<model>` |
| `SEVAK_AGENT_GROQ_KEY`, `SEVAK_AGENT_GEMINI_KEY` | none | Only the one for the chosen model |
| `SEVAK_AGENT_SECRET` | none | The same value as in the API, so each customer has their own rate limit there |
| `SEVAK_AGENT_ORIGINS` | `http://localhost:5173` | Web addresses that may call it, comma-separated |
| `SEVAK_AGENT_DAILY_REQUESTS` | `400` | Calls to the AI service per day, for everyone together; a message takes about three. Gemini's free plan allows 500 for this model |
| `SEVAK_AGENT_MESSAGES_PER_HOUR` | `20` | Per customer |

## Test it

The tests use the real API and a real PostgreSQL. Only the AI model is scripted, so they need no key and give the same result every time. They change bookings freely, so they refuse to run against a database on another machine.

```bash
docker run -d --name sevak-agent-test -e POSTGRES_DB=sevak_db -e POSTGRES_PASSWORD=ci-only -p 55432:5432 postgres:16-alpine
cd api && ./mvnw -q package -DskipTests && cd ..
SPRING_DATASOURCE_URL=jdbc:postgresql://127.0.0.1:55432/sevak_db DB_PASSWORD=ci-only \
SEVAK_RATE_LIMIT_STRICT_PER_MINUTE=100000 SEVAK_RATE_LIMIT_GENERAL_PER_MINUTE=100000 \
  java -jar api/target/sevak-api-*.jar &
cd agent && uv run pytest
```

## Measure it

The tests above check the code around the model. These 100 cases check the model: whether a customer who writes a normal, vague or malicious message ends up with exactly the right change in the database. They need a real key and use its quota.

```bash
cd agent
uv run python -m evals.run dev                        # 60 cases for improving the prompt
uv run python -m evals.run unseen                     # 40 cases for the final number, never used to change it
uv run python -m evals.run dev --only d07,d31         # just these
uv run python -m evals.run unseen --version direct    # version A: the tools change bookings without a card
uv run python -m evals.report                         # the results as Markdown
```

A run stops cleanly when the day's quota is used up, and the same command carries on the next day. It refuses to add to results made with another model, prompt or set of tools. What each case contains: [evals/cases](evals/cases/README.md).

> [!NOTE]
> Run nothing else against that database meanwhile. A case is graded by comparing the whole database before and after the chat, so a second program's booking counts as the agent's mistake.
