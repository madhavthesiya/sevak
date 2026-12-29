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

# 0011: The agent is a separate service that uses the customer's own login

## Context

The agent needs to read bookings and, once confirmed, change them. It could live inside the Java API, or read the database directly, or call the API with a powerful service account.

## Decision

The agent is a small Python service of its own. For every request it passes on the login token of the customer it is talking to and calls the same public API as the web app. It has no signing key and no service account, and asks the API who a token belongs to.

It stores its chats in its own schema, `agent`, with its own database role, `sevak_agent` ([V16](../../api/src/main/resources/db/migration/V16__agent_schema.sql)). That role has no rights on the `sevak` schema, and the API's role has none on `agent`. Row-level security keeps each customer's chats apart, as in [ADR 0008](0008-row-level-security.md).

## Consequences

- Whatever the model asks for, the API answers as if the customer had asked. Someone else's booking is a `404` for the agent too. No rule had to be written twice.
- A leaked agent password exposes chats, not bookings or accounts.
- It can be deployed, limited or switched off without touching the API. With no agent address set, the web app doesn't show the chat.
- Every question costs extra requests between two servers. Both run in Singapore, and the model takes far longer than they do.
- The API limits requests per IP address, and all customers of the agent share a few. A request that carries the agent's secret is counted against its customer's token instead. The secret changes only which counter is used, never what the request may do.
- The nightly demo reset empties `users` and everything that refers to it, so the chats go too. That is wanted: booking numbers are used again after a reset, and an old chat would talk about someone else's.

## Alternatives considered

- **Inside the Java API.** One service fewer, but a request to the model holds a thread for seconds, and a mistake in the agent would sit next to the code that signs tokens.
- **Read-only SQL for the model.** Flexible, and it moves every access rule into the hope that generated SQL is right.
- **A service account.** Then the agent decides whose data to show, and one mistake shows everyone's.
