---
layout: post
title: "Coding agents are blind after the merge. Ours read production."
categories: tech
tags: [ai, agents, autonomous-agents, context-engineering, observability, prometheus, logs, alerts, roadmap, datacrash]
comments: True
---

Most coding agents stop at `git push`. They know what the code says, and nothing about what happens next: whether it deployed, whether it is throwing errors, whether the number it was meant to move has moved, or where the project is supposed to go after this change. Anything they say about the running system is a guess.

On datacrash.io, across the dozen applications it runs, an agent working on an application gets more than the repository. It gets one verdict on how the project is doing, read access to what production reports about itself without holding a single key, and a rule that every measurable goal is planned against a number it can read back after the deploy. That is context engineering past the repo: the agent's context is the running system, not just its source.

<!-- readmore -->

## One verdict per project

Every project has its own page, and the first thing on it is one word: **healthy**, **attention**, **down** or **unknown**. It comes from four sources that already exist for every repository:

- the newest deploy,
- CI on the commit that is actually deployed (not the newest commit on the branch),
- open error groups in the error tracker,
- cards on the board that are Blocked.

The rules are read top to bottom and the first match wins. A failed deploy is **down**, whatever else is true. If any source cannot be read, the verdict is **unknown**. A red CI job on the running commit, open errors or a Blocked card mean **attention**. Only when every source answered and nothing matched is the project **healthy**.

{% include diagrams/project-health.html %}

> A timed-out error tracker is not green. Zero matches in a log is not evidence. An agent should be told what it could not see.

Two decisions matter more than the rest:

- **An unreadable source is never healthy.** A dashboard that shows green because the error tracker timed out is worse than no dashboard. The verdict says unknown, and the page lists every source with what it reported. A repository that has no error tracking at all shows "not tracked", not "no errors".
- **CI is judged on what runs, not on what was pushed last.** A red job on an unmerged branch says nothing about production. A red job on the deployed commit does.

The same page lists the project's open cards per column and its stored artifacts, so the state of the code, the work and the running system are read in one place, by the owner and by an agent alike.

## Reading production without holding a key

Telling an agent "check the logs" is useless if it cannot reach them, and dangerous if it can reach everything. The agent that checks a change after the deploy (Verify, described in [the previous post]({% post_url 2026/2026-12-02-merged-is-not-done %})) gets a small set of read-only tools:

- **Metrics.** A typed probe, not free-form queries: a metric, an aggregation, a window from five minutes to seven days, and a threshold. The result is either above or below the threshold, with the value that decided it.
- **Alerts.** Whether the project's alert rule group is loaded and evaluating without errors.
- **Logs.** A search for a given text over a time window, returning how many lines matched and the newest few, with credentials redacted.
- **Cluster state.** The fields of a named deployment, cron job, certificate or volume: is the image the merged one, did the last scheduled run succeed. Configuration values are shown, secrets only by name.
- **Public endpoints.** A plain GET to the hosts the checklist names, never signed in.

The agent holds no credential for any of this. Each run gets a grant scoped to its own project, and the proxy that serves the reads holds it, not the model. An agent working on one application cannot read another one's logs, even by mistake.

The tools are also honest about what they cannot prove. A log search that finds nothing reports that coverage is unknown: zero matches in a log window is not evidence that something did not happen, only that it was not seen. That distinction is the same one Verify makes between unmet and unverifiable, and it is what keeps a quiet log from being read as a clean bill of health.

## Goals that are measured

Most goals for a running application are about a number: a page gets faster, a job stops failing, a queue stops growing. So planning has a rule for them:

1. A measurable goal names an existing metric as its first checklist item.
2. If that metric does not exist yet, the pull request adds it, and a second item proves it is exported.
3. The plan states the baseline: what the number is today, so the result can be compared with something.
4. "Stays healthy" is not a wait of a week. It is an alert: the rule, a test that pins its threshold, and the rule group loaded. Once it is deployed, the card closes, and if the problem comes back, the alert reopens the matter.
5. When the telemetry needed to judge an outcome is missing, it comes first, as its own card. One card has one deliverable, and "add the metric" and "move the metric" are two.

The effect is that the agent never has to argue that a change helped. It names the number before writing the code, and Verify reads that number after the deploy.

## The direction

Health and metrics say where a project is. The other half is where it should go. Each project page holds a **roadmap**: an ordered list of goals, each linked to the issues that serve it. The owner adds, reorders and closes goals on the page.

The same page has a **project chat**. It is bound to that one repository and reads what the page shows: the health verdict with every source's reading, the roadmap, the stored artifacts and, for models allowed to see source, the repository's files. The owner can ask "what is in the way of the top goal?" and get an answer from the running system, the plan and the code together, not from the code alone.

{% include diagrams/goal-loop.html %}

What is not live yet, and is next:

- **Planning from the roadmap.** Today a card carries its own direction. Next, the planner reads the project's goals, so a plan can say which goal it moves and propose the cards that would move the top one.
- **Errors straight to cards.** New error groups opening a card on their own, with the stack trace and the affected commit, instead of being found by a sweep.

## What this buys

- **Work is judged against the running system.** A change is planned against a number, checked against that number after the deploy, and shown in a verdict that cannot be green by accident.
- **Agents see what the owner sees.** The same page, the same verdict and the same signals, read through tools that are scoped and hold no keys.
- **Missing visibility becomes work.** A goal without a metric, or a project without error tracking, is not a reason to guess. It is the first card.

If you're building or investing in this space, or want to see what this looks like on your own repositories, write to me at [3h4x@datacrash.io](mailto:3h4x@datacrash.io).
