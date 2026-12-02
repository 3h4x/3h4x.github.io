---
layout: post
title: "Merged is not done: how a change proves it is finished"
categories: tech
tags: [ai, agents, autonomous-agents, verification, definition-of-done, ci-cd, observability, datacrash]
comments: True
---

In [the post that introduced the platform]({% post_url 2026/2026-11-18-claude-code-agents-k3s-sandbox %}) I said the part I care most about is Verify: on datacrash.io a card is not done when its pull request merges, it is done when the thing it promised is observably true after the deploy. This post is about how that works: how a checklist is written so that a machine can check it, what counts as evidence, and what happens when the evidence is missing.

Verify ran about 1,300 times in the last 30 days, at an estimated 25 cents of model time per run. That is cheap enough to run after every merge, and it is the stage that closes an issue without a human.

<!-- readmore -->

## A checklist written to be checked

Every card gets a Definition of done when it is planned. The rule for writing it is that each item names an observable outcome, the tool that observes it, the target and what passes. Prose like "it works better" is not an item. These are:

| What the item checks | How it is written |
|---|---|
| a CI job on the merged commit | Unit tests pass on the merge `(ci: unit)` |
| one specific test | `(test: <exact test title>)` |
| the deploy | The merge is deployed `(deploy: merge)` |
| the merged source | `path/to/file` contains `expected text` |
| a public endpoint | `https://host/path` returns 200 and the body contains `ok` |
| a metric | `(metric: <a PromQL expression with a threshold>)` |
| a cluster object | a field of a named deployment or cron job has a value |
| an alert | the rule file, a test pinning its threshold, and the rule group loaded with no evaluation errors |

Two kinds of item are refused when the plan is published, before any code is written:

- **Items that wait on the clock.** "No errors for 7 days" or "stays quiet after the deploy" would keep a card open for a week and prove little. "Keeps working in production" is written as an alert with a test: once the alert is deployed and loaded, the card closes, and if the problem ever comes back, the alert fires and opens the matter again.
- **Manual items without a reason.** A human check is allowed only for what a machine cannot do: a phone, a wallet, a real login. Everything else must name its tool.

{% include diagrams/verify-checklist.html %}

## Evidence, not opinion

After the merge is deployed, Verify starts as its own run: a read-only agent in a separate sandbox, with no write access to the repository and network access only to the hosts the checklist names. It goes through the items one by one and reads the evidence each one asks for.

A few rules decide what counts:

- **Evidence is about this merge.** A test result counts only when it is tied to the merged commit: that commit itself, or another one that provably ran the same test on the same code. A result from another commit, an old run or a skipped job is missing evidence, not a pass. A green suite does not prove that one particular test ran.
- **Missing is not the same as failed.** A skipped test is not a failed test, and a collector that could not see something has not proven its absence.
- **Every positive result carries its provenance**: which check, which target, which merge commit and when it was observed. Evidence older than a day does not count.
- **The model does not grade itself.** The agent writes its verdict per item, but a trusted publisher, which is plain code and not a model, compares it with the stored evidence before anything is ticked. A failure that was observed cannot be relabelled as "could not check", and an item cannot be marked met while another check records it as broken.
- **Production is never signed into.** What a signed-in user sees is judged from the tests on the exact merged commit and an audit of the merged source, never from a test account on the live site.

The evidence is stored with the run, so the reason a card closed can be read back later, after the issue is gone from the board.

## Three answers per item, one per card

Each item ends in one of three states, and they are never merged into each other:

- **met**: the evidence was read and matches.
- **unmet**: a trustworthy check showed a defect.
- **unverifiable**: the tool, the access or the report needed to check it is not available.

What happens to the card follows from those states:

- **Everything met**: the issue closes itself and the card goes to Done. Nobody has to look.
- **Anything unmet**: the card goes back to Work with what failed. The next run starts from the failure, not from the original plan, and a repeated failure stops at a human after a few attempts instead of looping.
- **Something unverifiable**: a per-capability policy decides. Where the policy says *audit*, the card can close as **audited**, which is a separate result from verified: the unchecked item stays unchecked, is shown with a question mark, and the finding stays on a list of open gaps after the issue closes. Where the policy says *required*, the card waits for the owner.

{% include diagrams/verify-outcomes.html %}

In the last 7 days, about 46% of Verify runs found every item met and closed the card, about 26% found something unmet and sent it back to Work, and about a quarter ended with a decision for the owner. That last group is the honest part: the system says what it could not prove instead of guessing, and each such gap is a named, missing capability that can be built, not a vague "please check".

## Work that is delivered in phases

A large card is often delivered as several pull requests. Running a full Verify after the first one would only report that most of the checklist is not there yet. So a pull request says which phases remain. When it merges with green CI and a live deploy, the card goes straight on to the next phase, with no model run and one comment recording the CI and deploy result. Verify runs once the last phase is merged.

## What this buys

- **Done means one thing.** A closed card is either fully verified or audited with its gaps visible. "Merged" never stands in for either.
- **Checklists get better at the start, not the end.** Because every item must name its tool, a vague goal is caught when the plan is written, when changing it costs nothing.
- **The gaps form a roadmap.** Every item that could not be checked is recorded with its reason, so the list of missing checks says what to build next, ordered by how many cards it would have closed.

If you're building or investing in this space, or want to see what this looks like on your own repositories, write to me at [3h4x@datacrash.io](mailto:3h4x@datacrash.io).
