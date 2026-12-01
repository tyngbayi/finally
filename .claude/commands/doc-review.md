---
description: Review a planning document for ambiguities, gaps and simplification opportunities, writing findings to a separate review file
argument-hint: <filename in planning/, e.g. MARKET_DATA_SUMMARY.md>
---

Review the documentation file in the planning folder called $ARGUMENTS. Raise questions, clarifications and feedback, along with any opportunities to simplify.

Write your findings to `planning/<BASENAME>-REVIEW.md`, where `<BASENAME>` is $ARGUMENTS without its extension — so `MARKET_DATA_SUMMARY.md` produces `planning/MARKET_DATA_SUMMARY-REVIEW.md`.

Do not add your feedback to the document under review. Every file in `planning/` is a contract that downstream agents read as specification, and `planning/PLAN.md` in particular is inlined into every agent's context via `CLAUDE.md` — review commentary appended there would be consumed as though it were spec.

If $ARGUMENTS is `PLAN.md`, stop and say so instead: PLAN.md has a dedicated `reviewer` agent that writes to the established `planning/REVIEW.md`, and a second review file for the same document would fragment the findings.

If the target review file already exists, read it first and carry forward any finding the document has not resolved, noting for each whether it is now resolved, partially resolved, or still open.
