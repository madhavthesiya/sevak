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

# 0013: A timeout is not a failure

## Context

The customer presses Confirm, the agent calls the API, and no answer comes. The booking may have been cancelled a moment before the connection dropped, or the request may never have arrived. Reporting "failed" could be false, and simply trying again could make two bookings. The agent's own process can also stop between sending the request and writing down the result.

## Decision

A confirmed action has states of its own: `proposed → executing → done`, `failed` or `unknown`.

- `executing` is saved **before** the API is called, by one `UPDATE ... WHERE state = 'proposed'`. Of ten presses at once, one wins.
- A clear answer from the API ends in `done` or `failed`. No answer, or a server error, ends in `unknown`.
- The next time the chat is read, anything `unknown`, or `executing` for more than 30 seconds, is settled. A move, a booking and a complaint are sent again with the same `Idempotency-Key`, the action's ID, which the API runs at most once. A cancellation has no key, so the API is first asked whether the booking is already cancelled.
- 15 minutes after the card expired nothing is sent again. The customer is asked to look at My bookings.

## Consequences

- The customer sees "checking whether it went through" instead of a wrong answer, and the page asks again by itself.
- No background worker is needed, which matters on hosting that runs code only during a request. The price is that a result can stay open until the customer looks.
- Complaints had no idempotency key, so they got one ([V17](../../api/src/main/resources/db/migration/V17__complaint_idempotency.sql)). Before, a retried complaint was filed twice.
- A slow request and the one that settles it can overlap. The API's key makes that harmless, and the slow one can't overwrite the result: it may finish only the attempt it started.
- Tests cut the connection before the request arrives and after the change is saved, answer with a `502`, and stop the service half-way, for each kind of action.

## Alternatives considered

- **Retry at once inside the request.** Helps with a short glitch, and is still wrong when the service itself stops. It is used only for the API's own `503 busy`, which says that nothing was saved.
- **A queue with a worker.** The usual answer at a larger scale. Here it would be a second service to run for a few actions a day.
- **One transaction over both.** The agent and the API have separate roles and connections, on purpose ([ADR 0011](0011-a-separate-agent-service.md)).
