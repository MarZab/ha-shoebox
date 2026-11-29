---
id: TASK-69
title: 'Release: show and warn about an untagged version'
status: Done
assignee:
  - '@claude'
created_date: '2026-11-29T08:32:00Z'
updated_date: '2026-11-29T08:41:00Z'
labels:
  - release
dependencies: []
priority: medium
type: task
ordinal: 69000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
A version bump reached GitHub without its tag: manifest.json was bumped and committed by hand and pushed, so CI ran but the release workflow, which starts on a v* tag, never did. mise run release without an argument only printed the version, so nothing showed that it was not released.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 mise run release without an argument says whether the current version is released (has its tag) and how to release it if not
- [x] #2 Releasing past a version that has no tag warns that it is skipped
- [x] #3 AGENTS.md and docs/release.md say the version changes only through mise run release
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 `mise run check` passes
- [x] #2 New or changed behaviour is covered by tests
- [x] #3 README and AGENTS.md match the change
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
release.py version_notes(): without an argument the version is shown with whether its tag exists, and how to release it if not; releasing another version while the current one has no tag prints a warning that it is skipped. A warning, not a refusal: skipping an unreleased version is a valid choice (0.4.0 -> 0.4.1 here). The tag is looked up locally, as the existing checks do.

The hint follows CHANGELOG.md: when the untagged version has no section of its own (its changes moved on), it names the newest newer section to release instead (here mise run release -- 0.4.1), not the untagged version.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
mise run release shows whether the current version is released (and, from CHANGELOG.md, which version to release) and warns when an untagged version is skipped; the docs and AGENTS.md forbid hand-edited versions.
<!-- SECTION:FINAL_SUMMARY:END -->
