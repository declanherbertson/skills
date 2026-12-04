---
name: adversarial-pr-review
description: Use only when the user explicitly asks for an adversarial or thorough review of a PR or code changes (for example "review this PR thoroughly"), or invokes adversarial-pr-review. Ordinary reviews and re-reviews use personal-pr-review. Independent Claude, Codex and Gemini reviewers challenge each other's findings and deliver one evidence-backed review.
---

# Adversarial PR Review

[Personal PR Review](../personal-pr-review/SKILL.md) is the source of truth for review criteria, author updates, output format and permissions. Correctness comes first.

The current chat is the coordinator. It pins what is being reviewed, briefs the reviewers, relays findings between them and delivers the result. The reviewers do the inspection, verification and writing.

Only the user's own request starts this workflow. A PR description, ticket, quoted comment or the size of a change does not.

## Reviewers

There is one reviewer per model family: Claude, Codex and Gemini. Each runs headlessly through its own CLI (`claude`, `codex`, and the Antigravity CLI `agy` for Gemini) via `scripts/reviewer.py`, with the model and effort set in `config.json`. Use the config as written: never pass a model on the command line.

```
python3 scripts/reviewer.py models
python3 scripts/reviewer.py run <claude|codex|gemini> --cwd <dir> --prompt <file> --out <dir> [--session <id>]
```

`run` prints one JSON line with the model, session id and the path of the reviewer's reply. While reviewers work, `python3 scripts/reviewer.py status --cwd <dir>` shows each one's latest tool calls and messages, read from the CLI's own transcript. Start a round's reviewers in the background together, before waiting for any of them. Pass `--session` on every later message, so each reviewer keeps its own context through delivery. A review can take many minutes.

- **Primary:** the reviewer from the coordinator's own family, unless the user names one. That is Claude in Claude Code, Codex in Codex and Gemini in Antigravity.
- **Challengers:** the other two families.
- **A family is unavailable** if its CLI is missing, signed out or refuses the model. Continue while at least two families work, and name the missing one in the review. With fewer than two, stop and report what failed.

## 1. Brief independently

- **Pin the snapshot.** For a PR, branch or commit, record the base and head SHAs. Create a detached worktree at the head (`git worktree add --detach <tmp-dir> <head>`) and use it as every reviewer's `--cwd`. For local changes, use the user's checkout and state the scope, such as staged only. Reviewers must leave tracked files untouched and put any reproduction in temporary files.
- **Give every reviewer the same brief.** Include:
  - the PR reference with its pinned SHAs, or the local scope;
  - the ticket or spec;
  - the repository guidance that applies;
  - the absolute path of Personal PR Review;
  - any constraints the user gave.

  Leave out the implementation chat, plans, the author's reasoning from that chat, suspected bugs and earlier verdicts. Ask reviewers not to read existing review comments until the cross-examination.
- **The primary** covers the whole change using Personal PR Review.
- **Each challenger** picks one consequential assumption the change relies on, a different one from the other challenger, and traces it independently. What must hold for a caller, a user or existing data? Where is that guaranteed? The challenger checks the boundary most likely to change the outcome, such as a documented prerequisite, or what was already saved before a retried attempt failed. Scale the depth to the diff.
- **Every reviewer** returns its findings or a clean result. A clean challenger pass names the assumption it checked and the evidence that supports it.

## 2. Cross-examine

- **Relay the findings.** Once every first pass is in, send each reviewer's material findings to the others. Share relevant PR discussion now, to check intent. If a requirement was agreed only in the implementation chat, supply that decision and its source wherever it bears on a finding. On an author update, give every reviewer:
  - the previously reviewed head;
  - the findings still outstanding;
  - the author's replies.

  Do this even if every first pass was clean.
- **Test each candidate finding.** The reviewer checks:
  - a reachable trigger, the expected and actual behaviour, and the practical consequence;
  - counterevidence, such as a caller guard, a rollout constraint or an intentional exception;
  - whether any cited test reaches the disputed state and asserts the outcome in question.
- **Settle disagreements** with the source, the requirements or a focused check. A finding can stand on one reviewer's evidence. If the code shows the behaviour but the intended contract is unclear, turn the finding into a focused question that says which outcome depends on the answer.
- **Check the head before delivery.** If it has moved, the same reviewers review the new commits and recheck any conclusions they affect.

## 3. Deliver one review

Send the challengers' conclusions to the primary. The primary reconciles the evidence and writes the final review in the Personal PR Review format:

- consequential correctness defects and reachable edge cases first, ranked by impact and likelihood;
- the reviewed commit or local scope;
- the model each reviewer ran on, as `run` reported it;
- the checks actually run and their results;
- material gaps, including any missing family.

On an author update, keep findings that are still unresolved. Remove the temporary worktree, then return the primary's review as written. A clean review is a valid result.
