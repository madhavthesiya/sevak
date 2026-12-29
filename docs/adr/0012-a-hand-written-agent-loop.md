<p align="center">
  <a href="../../README.md"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="../images/logo-dark.png">
    <img alt="SEVAK" src="../images/logo-light.png" height="30">
  </picture></a>
</p>

<p align="center">
  <b>Decisions</b> &nbsp;·&nbsp;
  <a href="../BENCHMARKS.md">Benchmarks</a> &nbsp;·&nbsp;
  <a href="../schema/README.md">Schema</a> &nbsp;·&nbsp;
  <a href="../schema/CONCEPTUAL_MODEL.md">Conceptual model</a> &nbsp;·&nbsp;
  <a href="../SEVAK_Normalization_Proof.md">Normalization</a> &nbsp;·&nbsp;
  <a href="../DEPLOYMENT.md">Deployment</a>
</p>

# 0012: A hand-written agent loop instead of a framework

## Context

An agent is a loop: send the conversation and the tool list to the model, run the tools it asks for, add their results, repeat until it answers. Frameworks such as LangGraph provide that loop together with memory, retries and ways to pause for a person.

## Decision

Write the loop by hand: [`loop.py`](../../agent/sevak_agent/loop.py), under 100 lines. It stops after 8 tool calls or 60 seconds. The model is behind an interface with one method, `complete`, with one implementation for Groq and Gemini, which speak the same format, and scripted ones for the tests.

## Consequences

- The part that matters here, a pause that survives a restart and ends in exactly one change, is a table and a few conditional `UPDATE`s that can be read and tested directly. In a framework it would be spread over its checkpoint format and ours.
- Limits are plain code: calls to the AI service are counted in the database before each one, so the free quota can't be overrun by many chats at once.
- The tests replace only the model. The API, the database and the network calls are real, and CI needs no key.
- Changing the model is one setting. The two were compared on the same cases before one was chosen.
- "The same format" is not the same behaviour. Gemini obeys only the last system message and drops earlier ones without an error, so for a while it ran without SEVAK's rules, and invented a cancellation fee. The development cases showed it; the scripted tests could not. Everything SEVAK says is now one message ([`model.py`](../../agent/sevak_agent/model.py)).
- Streaming, parallel agents and tracing would have to be built. A chat about one customer's bookings needs none of them.

## Alternatives considered

- **LangGraph.** A good fit for long workflows with many branches. This one has a single loop and a single kind of pause.
- **The AI services' own agent products.** They would tie the project to one of them, and not all are free.
