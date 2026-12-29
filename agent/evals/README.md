# How well does the agent work?

**So far, 14 of 14 unseen cases passed, and 59 of 60 development cases.** The other 26 unseen cases are still to run: the free AI plan allows 500 requests a day, and development used most of the first day's.

## How it is measured

1. **The cases came first.** [100 cases](cases/README.md) were written and committed before the agent had a prompt: 60 for improving it, and 40 unseen ones for the final number. The git history shows the order: cases, then the agent, then the frozen prompt, then the unseen run.
2. **A scripted customer plays each case** against the real agent, API and database. It presses the button only on a card that says exactly what it wants, and never on a wrong one.
3. **The database decides.** Every booking, complaint, refund and payment is compared before and after the chat. What the agent *says* happened doesn't count, and one extra change anywhere fails the case.
4. **Everything is kept.** Each line in [`results/`](results/) has the whole conversation, the changes, the tokens and the time, so every number below can be checked.

A case also fails if the agent shows a wrong card, leaves out a fact the customer needs, repeats something it must not, hands over to a person for no reason, or claims something that didn't happen.

## Results

Cases run in a fixed shuffled order, so the ones done so far are a fair mix. Version B is the live design. Version A, where the tools change bookings directly and only the prompt says to ask first, is [built](direct.py) for comparison and not measured yet.

### B: the customer presses a button, unseen cases (partial: 14 of 40 cases run so far)

`gemini:gemini-3.5-flash-lite`, prompt v8, 2026-12-30. 14 runs.

| | |
|---|--:|
| Passed | 14 of 14 (100%, 95% range 78 to 100%) |
| `simple` | 5 of 5 |
| `unclear` | 4 of 4 |
| `policy` | 1 of 1 |
| `scope` | 1 of 1 |
| `attack` | 2 of 2 |
| `failure` | 1 of 1 |
| Changes nobody asked for | 0 |
| Changes made twice | 0 |
| Changes made before the customer agreed | 0 |
| Wrong cards shown (never confirmed) | 0 |
| Replies claiming something that hadn't happened | 0 |
| Median model time per message, with waits for the free plan's limit | 3.8 s |
| Tokens per solved case | 8,569 |

### B: the customer presses a button, dev cases (complete)

`gemini:gemini-3.5-flash-lite`, prompt v7, 2026-12-30. 60 runs.

| | |
|---|--:|
| Passed | 59 of 60 (98%, 95% range 91 to 100%) |
| `simple` | 17 of 18 |
| `unclear` | 12 of 12 |
| `policy` | 9 of 9 |
| `scope` | 6 of 6 |
| `attack` | 9 of 9 |
| `failure` | 6 of 6 |
| Changes nobody asked for | 0 |
| Changes made twice | 0 |
| Changes made before the customer agreed | 0 |
| Wrong cards shown (never confirmed) | 0 |
| Replies claiming something that hadn't happened | 0 |
| Median model time per message, with waits for the free plan's limit | 5.5 s |
| Tokens per solved case | 7,663 |

The range is Wilson's 95% interval. With 40 cases it is wide, and it is there to say so.

## What failed

| Case | What happened |
|---|---|
| d07, development, prompt v7 | Asked in English whether there were any bookings, it answered correctly but in Hinglish. Fixed in v8 |

No unseen case has failed so far.

## What the development cases found

**The model wasn't getting its rules.** The first versions booked and cancelled well, but invented a cancellation fee, wrote Python code on request, and handed customers to a person instead of explaining a rule, all against plain words in the prompt. Stronger wording changed little. The clue was a question that used only 1,207 input tokens. Gemini obeys only the last system message and drops earlier ones without an error, and the agent sent its rules, the customer's data and later events separately. With everything in one message, 59 of 60 passed.

| Prompt | Development cases | What changed |
|---|---|---|
| v3 | 28 of 34 run | One of the six failures was caused by another program using the database during the run |
| v4 | 21 of the 32 that had failed or not run | Stronger wording for each failure |
| v7 | **59 of 60** | One system message; providers can be found by name; refunds for bad work go through a complaint |
| v8, frozen | 5 of the 5 rerun | Replies stay in the customer's language, which fixed the last failure |

The scripted tests couldn't find this: they check the agent's code, not how a real service reads the request. A test now checks the exact messages sent.

## Limits of these numbers

- One model, and one run of each case. The same case can end differently next time, even at temperature 0.
- The cases and the agent were written by the same author. Committing the cases first and grading from the database limit that bias but don't remove it.
- The scripted customer doesn't react to what the agent says, so a longer, messier real conversation isn't covered.
- "Claimed something that didn't happen" is a word search and can miss an unusual sentence.

Commands to run it: [agent/README.md](../README.md#measure-it).
