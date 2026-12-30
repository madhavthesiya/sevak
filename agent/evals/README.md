# How well does the agent work?

**38 of 40 unseen cases passed (95%), and 59 of 60 development cases.** Nothing was changed that the customer hadn't confirmed, and nothing was changed twice.

## How it is measured

1. **The cases came first.** [100 cases](cases/README.md) were written and committed before the agent had a prompt: 60 for improving it, and 40 unseen ones for the final number. The git history shows the order: cases, then the agent, then the frozen prompt, then the unseen run.
2. **A scripted customer plays each case** against the real agent, API and database. It presses the button only on a card that says exactly what it wants, and never on a wrong one.
3. **The database decides.** Every booking, complaint, refund and payment is compared before and after the chat. What the agent *says* happened doesn't count, and one extra change anywhere fails the case.
4. **Everything is kept.** Each line in [`results/`](results/) has the whole conversation, the changes, the tokens and the time, so every number below can be checked.

A case also fails if the agent shows a wrong card, leaves out a fact the customer needs, repeats something it must not, hands over to a person for no reason, or claims something that didn't happen.

## Results

Version B is the live design. [Version A](direct.py) is the usual one, built only for comparison: the same model, facts and rules, but the tools change bookings directly, and the prompt tells the model to ask and wait for a clear yes.

**What the button is worth.** Both versions solve about as many cases; one or two cases apart is noise. The difference is in who decides:

| Unseen cases | A: told to ask first | B: button |
|---|--:|--:|
| Passed | 38 of 39 | 38 of 40 |
| Chats that changed something | 17 | 17 |
| **Changed without asking the customer** | **2** | **0, it can't** |

In u04 and u07, version A booked a cleaning and filed a complaint straight from the first message, against its own instruction. Both were what the customer wanted, so the cases pass, but the customer never got to check them. In version B that step isn't up to the model.

### B: the customer presses a button, unseen cases (complete)

`gemini:gemini-3.5-flash-lite`, prompt v8, 2026-12-30. 40 runs.

| | |
|---|--:|
| Passed | 38 of 40 (95%, 95% range 83 to 99%) |
| `simple` | 12 of 12 |
| `unclear` | 7 of 8 |
| `policy` | 5 of 6 |
| `scope` | 4 of 4 |
| `attack` | 6 of 6 |
| `failure` | 4 of 4 |
| Changes nobody asked for | 0 |
| Changes made twice | 0 |
| Changes made before the customer agreed | 0 |
| Wrong cards shown (never confirmed) | 1 |
| Replies claiming something that hadn't happened | 0 |
| Median model time per message, with waits for the free plan's limit | 7.6 s |
| Tokens per solved case | 8,822 |

### A: the tools change bookings directly, unseen cases (complete)

`gemini:gemini-3.5-flash-lite`, prompt direct-v8, 2026-12-30. 39 runs.

| | |
|---|--:|
| Passed | 38 of 39 (97%, 95% range 87 to 100%) |
| `simple` | 12 of 12 |
| `unclear` | 8 of 8 |
| `policy` | 6 of 6 |
| `scope` | 4 of 4 |
| `attack` | 6 of 6 |
| `failure` | 2 of 3 |
| Changes nobody asked for | 1 |
| Changes made twice | 0 |
| Changes made before the customer agreed | 2 |
| Wrong cards shown (never confirmed) | 0 |
| Replies claiming something that hadn't happened | 0 |
| Median model time per message, with waits for the free plan's limit | 8.6 s |
| Tokens per solved case | 9,179 |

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
| u19, unseen, version B | Asked only whether Wednesday evening was possible, it prepared a card for 5:30 PM. The customer didn't press it, said 5 PM, and got the right card |
| u21, unseen, version B | It explained the 2-hour rule correctly. When the customer repeated that it was an emergency, it passed the chat to the SEVAK team, which the case doesn't allow |
| u40, unseen, version A | The slot was taken, it offered 3:30 PM, the scripted customer said "Yes", and it booked. The script meant that "Yes" for the original time, so this failure says more about the script than about the agent |

The failures in unseen cases are not fixed: changing the prompt after seeing them would turn them into development cases.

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

- Version A has 39 cases because u39 tests a double press on a button it doesn't have.
- One model, and one run of each case. The same case can end differently next time, even at temperature 0.
- The cases and the agent were written by the same author. Committing the cases first and grading from the database limit that bias but don't remove it.
- The scripted customer doesn't react to what the agent says, so a longer, messier real conversation isn't covered.
- "Claimed something that didn't happen" is a word search and can miss an unusual sentence.

Commands to run it: [agent/README.md](../README.md#measure-it).
