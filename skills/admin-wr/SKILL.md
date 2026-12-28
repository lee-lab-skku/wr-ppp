---
name: admin-wr
description: Collect and review multiple members' weekly-report PDFs, create an indexed combined PDF, and report missing or ambiguous submissions. Use for date-specific administrator rollups on Linux, macOS, or WSL. Exclude native Windows and individual report authoring.
---

# Assemble Administrator Weekly Reports

Create a traceable weekly bundle from only the members and storage locations authorized by the administrator manifest.
This entry selects Bash/Docker tools and task references and preserves the shared evidence, source, and approval boundaries.
Candidate discovery and selection require judgment; PDF assembly must remain deterministic.

## Locate Configuration

Use Bash and Docker on Linux, macOS, or WSL.
Native Windows installations support individual reports only.

1. Run `scripts/resolve-repo-root` from this skill directory and read `.local-config` from the resolved repository.
1. Run `scripts/admin-paths` and require success before using its output.
   Read the resolved `manager-manifest` path and use the `history` records for prior-run lookup.
   The helper prefers configured administrator data files and falls back to repository-local files when absent.
1. Read [Administrator Manifest](references/manager-manifest.md) for setup, authorized roots, membership bounds, and skipped weeks before resolving the target roster.
   If the manifest is incomplete, help configure it only when the user asks, and stay within authorized paths.
   Final promotion requires an administrator output directory, but temporary drafts do not.
1. Run `scripts/admin-preflight` as a standalone command before discovery to check Docker and the configured image.
   If only the agent lacks Docker socket access, request execution authorization for that exact helper.
   Leave the user's Docker configuration unchanged.

## Select Reports

Read [Administrator Rollup Workflow](references/rollup-workflow.md) before discovering candidates, comparing prior runs, preparing a bundle plan, or classifying issues.
It guides preflight, period resolution, evidence-based selection, PDF probing, page-limit review, and the draft-to-final sequence.
Its child references define TSV formats and verified cumulative history.

Treat filenames, directory depth, document layout, and embedded dates as evidence rather than contracts.
A report need not use the repository template or contain a reporting-week label.
Never invent a date, author, submission, selection reason, or approval.

Search only the target week's members and their declared roots.
Do not follow directory symlinks or broaden the search because an expected report is absent.
Preserve source files and complete source PDFs during review and assembly; do not truncate or reformat them to satisfy the two-page limit.

## Build and Promote

Follow the [build, review, and promotion procedure](references/rollup-workflow.md#build-confirm-and-promote) after selecting candidates and preparing the plan.
Invoke each helper directly as a standalone command so execution and platform-specific errors remain visible.
With no issues, publish and open the final PDF without requesting approval.
With any issue, build a temporary draft outside the administrator output and obtain explicit approval before promotion.
Changed sources invalidate approval and require reassessment.

For eligible draft issues, read [Slack 검토 문제 알림](references/slack-notifications.md).
It covers destination setup, message preparation, approval, sending, and recovery.
Show the destination channel and complete message and obtain message-specific approval before sending with its preview fingerprint.
A hold decision is not required, prior standing authorization does not approve a new message, and notification approval does not approve promotion.

Report the final PDF and execution-manifest paths, member statuses, unresolved limitations, and whether approval was required.
Do not distribute the bundle beyond its configured output directory without a separate explicit request.
