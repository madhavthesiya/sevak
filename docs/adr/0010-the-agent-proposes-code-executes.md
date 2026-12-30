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

# 0010: The support agent proposes, code executes

## Context

The support agent can cancel, move and make bookings. A language model picks its tool calls from text, and some of that text comes from other people, such as a booking's notes. It can misread a request, pick the wrong booking, or follow an instruction hidden in data. The usual protection is a line in the prompt: "ask before you change anything". That is a request to the model, not a rule.

## Decision

No tool the model has can change anything. For a change it can only call a `propose_` tool, which:

1. reads the booking, price or free times from the API and refuses what the rules don't allow, saying what is possible instead;
2. saves the exact API request, and a card built from the API's data;
3. returns "nothing has changed yet".

The customer sees the card with a button. Pressing it sends only the card's ID, and [`actions.py`](../../agent/sevak_agent/actions.py), ordinary code, runs the saved request. The database role has no right to edit a saved request or its card, so what runs is what was shown.

## Consequences

- A tricked or confused model can at worst show a wrong card. The customer sees the wrong booking or time on it and doesn't press the button.
- The model can't confirm for the customer. A "yes" typed in the chat, or planted in a booking's notes, does nothing.
- The model never decides what the card says. Prices, names and times come from the API at that moment, and a new booking carries the total it showed: if the price has changed, the API refuses with `409 price-changed`.
- The model learns that something happened only from an event the service adds after the API has said so. The reply text can still be wrong, so the evals look for claims of changes that didn't happen, and the card always shows the true state.
- It costs one press for every change, even an obvious one.

## Alternatives considered

- **Tools that write, with "ask first" in the prompt.** The common design, and less code. [Measured](../../agent/evals/README.md#results) as version A on the unseen cases: it solved about as many, but in 2 of the 17 chats where it changed something it didn't ask first.
- **A second model that checks the first.** Another model that can be wrong, at twice the cost, on a free quota.
- **Undo instead of confirm.** A cancelled slot can be taken by someone else within seconds, so not everything can be undone.
