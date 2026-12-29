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

# 0009: Move a booking in place, through one database function

## Context

Until 3.3.0 the only way to change a booking's time was to cancel it and book again. That gives up the old slot before the new one is certain, refunds a paid booking and charges it again, and reprices it: the provider's price may have gone up, and the coupon may have expired or run out.

## Decision

`POST /bookings/{id}/reschedule` changes the start and end of the existing booking and nothing else. Price, items, coupon, payment, address and provider stay as they were. `fn_reschedule_booking` does it in one short transaction:

1. Find the booking's provider, and only if the booking belongs to the caller.
2. Take the provider's advisory lock, then lock the booking's row. Making a booking takes the provider's lock first too, so the two can't deadlock.
3. Check the status, that the booking still starts when the customer thought it did, that the old and the new start are both at least 2 hours away, and that the provider works at that time.
4. Update the times and add one row to `booking_reschedules`.

The function is `SECURITY DEFINER`. `sevak_app` has no privilege to update a booking's times or to write the history, so a bug in Java can't skip the checks or forge a move.

A confirmed booking stays confirmed. The new time is inside working hours the provider published and is free, which is what a provider agrees to for any new request.

## Consequences

- The exclusion constraint checks the new range against every other booking but not against the row's own old range, so moving a two-hour job by 30 minutes just works. No code was needed for that.
- The request carries `expectedStart`, the time the customer was looking at. Two tabs can't overwrite each other's move: the second gets a `409`. It works like a version column, without adding one.
- The move and a retry of it share an `Idempotency-Key`, as creating a booking does. A repeat changes nothing and returns the booking as it is now.
- The history stores only the old start, the new start and when. A booking's length and customer never change, so its ends and who moved it follow from `booking_id`; storing them again would break BCNF.
- A provider isn't asked again. If they can't do the new time they can still cancel, which refunds the customer. The jobs page says where a job was moved from.
- Changing the services or the address is still cancel and rebook, because both change the price or who can do the job.

## Alternatives considered

- **Cancel and rebook in one transaction.** Keeps the slot safe, but still needs a refund, a second payment and a new price, and the booking number changes.
- **Send a moved booking back to *pending*.** Safer for the provider, but a customer with a confirmed booking could lose it by asking for a different time.
- **`UPDATE` from Java under row-level security.** It would need a column privilege on the times, and then every rule would live only in Java.
