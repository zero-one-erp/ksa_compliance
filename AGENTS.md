# AGENTS.md: ksa_compliance

<!-- BEGIN ZERONE-STANDARDS v=1.3.10 src=sha256:d13cc4336c8a80a0325efe3cd1cf0e52a66a189634d2c312b9f684059cc1d87b body=sha256:3e730a3e209d5fa7782eada286062b46357df558b1c88f58ead9e273d0b140a2 -->
<!-- Generated for ksa_compliance from zero-one-erp/zerone_erpnext standards/ (sets: core, frappe-app). Do not edit between the markers: change standards/ and regenerate. Checked by .zerone/standards/zstd_check.py block. -->

## ZerOne shared rules (all repos)

Source: `zerone_erpnext/standards/working-agreement.md` (rules with their owner sources). Repo-specific rules follow outside this block.

- **Authority:** owner decisions (`zerone_erpnext/standards/decisions.md`) > these standards > implementation docs; code never wins by merely existing. (§1)
- **Owner:** a developer. Answer clearly and technically (files, shas, commands, numbers). A question is not an instruction. (§1)
- **Material choice** (user-visible behaviour, cross-repo contract, data, money, security, cost, hard to undo): give the four best options with trade-offs and one recommendation, then wait. Never reopen an approved choice. (§2)
- **Branches:** task branch in its own worktree off fresh `origin/main`; base is `main` even if the GitHub default is a release branch. Never commit to `main`. Stage files by name, never `git add -A`. (§3)
- **PRs and merges:** open PRs; no deploys, production changes or purchases without the owner's order. Merge only what an independent review approved at that exact head, via `zerone_server/ops/github/merge-reviewed.sh` pinned to the reviewed 40-char sha. (§3)
- **Reviews pin one sha:** a new push voids the approval. Reviewer is never the author; never fake an approval. (§3)
- **No force-push** on a branch with an open PR. **No AI attribution** in commits, PRs, tags or release notes. (§3)
- **PR body:** the repo's `.github/pull_request_template.md` sections, including "What else this touches" (callers/consumers in other repos, contracts, cleanup done, retired layers touched) and "Tests / sabotage shown". (§3)
- **Every bug gets a fix PR** with a test that fails before and passes after. Every new guard is shown failing on a sabotage case, then passing. (§4)
- **Tests:** baseline on a fresh base before editing, full run after the last edit; report counts and failing names. Claims say what they were measured against. Lane shots pass the digits assert. (§4)
- **Cleanup in the same change:** a replacement removes the old code when safe; otherwise register it in `standards/retired-layers.json` (old, replacement, why not yet, owner, milestone, deletion evidence; never invent a teammate's commitment). New references to retired layers are blocked. Baselines only shrink; a new suppression needs `reason:` on the same line or an added line above. (§5)
- **Scanners are not proof:** never delete migrations, Frappe hooks, string-imported modules, Vue entry points, generated assets, compat code, release branches or public APIs only because a tool says "unused". (§5)
- **Boundaries:** never modify Frappe/ERPNext core; ERPNext owns accounting (no direct GL writes, no parallel ledger); theme design (and desk Ctrl+P CSS) in `zerone_theme`, strings in `zerone_translation`, PDFs in `zerone_print`; no secrets in code, logs, PRs or output. (§6)
- **Instruction files** hold current rules only; history and handoffs go to `docs/`, linked. Keep `AGENTS.md` within its byte budget (Codex reads at most 32 KiB in total and truncates silently). (§5)
- **Token efficiency:** bounded briefs (ownership, acceptance checks, file references, no restating); delta-only status; fresh non-forked lanes, reuse a reviewer for deltas; Sonnet for routine work, stronger models for reasoning, security, money, permissions; completion notifications, not polling; selective batched reads, capped output, full logs on disk; evidence keyed to sha + command + result + log + inputs, reused only while inputs are unchanged, affected checks rerun after edits plus final gates; reviews keep dependency coverage, never self-approval; checkpoint before compaction; four options only for unresolved choices; no cache-counter cost claims; fixtures from real read-only API samples. (§8)
- **Limits:** no branch protection on this plan. Hooks, CI and the merge tool do not stop direct pushes, GitHub-button merges or `--no-verify`; bypassing them breaks this agreement. (§7)

## Frappe app rules

- Extend through `hooks.py`, doctypes, fixtures, patches and client scripts; never edit Frappe/ERPNext core.
- Hooks, `doc_events`, `scheduler_events`, whitelisted methods, `patches.txt` and fixtures are referenced by string: grep for the dotted path before calling anything unused.
- Patches and migrations are never deleted once released; a renamed field keeps a patch.
- Permission checks stay explicit: every `ignore_permissions=True` / `frappe.flags.ignore_permissions` needs a reason line; SQL is parameterised, never built from strings.
- Nothing secret (OTP, tokens, sids, site config, invitation links) reaches Error Log, tracebacks, Version rows or Email Queue.

## Contracts of ksa_compliance (generated from standards/contracts.json)

- none registered yet

Files, readers, change recipes: `.zerone/standards/contracts.json`; owners and flows: zerone_erpnext `standards/system-map.md` (neither loads by itself). Changing a stable contract's surface: update its fixture (`.zerone/contracts/`) and link each consumer repo's PR. New whitelisted methods, boot keys, cross-repo references: register them (contracts.json, or this repo's `.zerone/endpoints.json` for its own endpoints; `zstd_check.py contracts`, `surface`).
<!-- END ZERONE-STANDARDS -->

## Repo-specific rules

- The ZATCA unit of an invoice: `ksa_compliance/zatca_unit.py` (stored on Sales Invoice Additional Fields `business_settings`; a credit note takes its original's; other apps choose through the `zatca_unit_for_invoice` hook, see hooks.py). Never find a unit by company alone where an invoice is at hand: use `ZATCABusinessSettings.for_invoice`.
- A company may have several Active units (K2): its default unit (`is_default_unit`, exactly one Active per company, `zatca_unit.default_unit`) takes whatever nothing chose; a by-company lookup of a unit reads it, never an order by age. The mark moves only by `zatca_unit.set_default_unit` (platform owner, cut-over tool) or to the Create New replacement of the revoked default. Both only for whom the `zatca_may_move_default_unit` hook allows (none declared: nobody); a one-unit company's renewal needs no one's leave. Each Active unit has its own unit name and serial (`refuse_a_clashing_unit`). Never Revoke → Create New to add a unit.
