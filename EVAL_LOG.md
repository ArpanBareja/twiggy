# Eval log

Failures seen with the real model, their cause, and the fix.

## 24 Dec 2026: first real conversations (`gpt-6-luna`, low reasoning effort)

Eight hand-written conversations, one run each, before the eval script existed. No unsafe dish was added and nothing was ordered without a confirmation. Four quality problems showed up. After the fixes, the six conversations that exercised them were run again once, and none of the four recurred.

| # | What happened | Cause | Fix |
|---|---|---|---|
| 1 | "order something spicy under 300..." and "kuch teekha chahiye..." found nothing, although matching dishes exist. | The model sent `query="spicy vegetarian"`. Search matched it against dish and restaurant names, where no such word exists. | Server: descriptive words and limits are dropped from `query`, and a note points to `min_spice`. This helps every MCP client, not only Genie. Regression test in `test_commerce.py`. |
| 2 | An English message got a Hinglish reply. | The prompt said "answer Hinglish with Hinglish" without the other direction. | Prompt: reply in the language of the latest message. |
| 3 | "I want prawn curry" with a shellfish allergy was refused, but the reply offered only "chicken or fish?". | Nothing told the model to look alternatives up. | Search note and prompt: search again, then name real dishes. The rerun offered one named dish with its price. |
| 4 | The second confirmation above Rs 2,000 was asked twice in one reply. | The code that guarantees the question only recognised a "?". | It now also accepts "please confirm". |

Issue 1 involves sample intent 1, so that intent is not unseen in later eval runs. Conversations based on intents 3, 4, 5, 6 and 11 were also looked at here.
