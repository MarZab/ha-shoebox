---
id: TASK-68
title: 'Panel: play videos'
status: Done
assignee:
  - '@claude'
created_date: '2026-11-29T08:14:00Z'
updated_date: '2026-11-29T08:20:00Z'
labels:
  - panel
milestone: m-4
dependencies: []
priority: medium
type: feature
ordinal: 68000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Videos in the panel could only be downloaded: clicking one did nothing, so checking what a clip is meant saving it first. Any video the browser can play now plays in a dialog, through the admin download view (signed URL, Range requests for seeking).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Clicking a video, or Open in its menu, plays it in a dialog with controls and a download button
- [x] #2 Any video format the browser reports it can play opens (canPlayType); others keep Download only
- [x] #3 A video that turns out not to decode shows a message instead of an empty player
- [x] #4 English and Slovenian; docs/panel.md and CHANGELOG describe it
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 `mise run check` passes
- [x] #2 New or changed behaviour is covered by tests
- [x] #3 README and AGENTS.md match the change
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
The player is a <video> in the panel dialog, src a URL to the download view signed through auth/sign_path for four hours (every Range request while playing and seeking needs a valid signature); removing the dialog stops playback. Playability comes from the browser: extension to MIME type (mp4, m4v, mov, webm, mkv, ogv, 3gp, ts, avi, wmv, mpg, flv, ...) and video.canPlayType, cached per extension. A decode error shows a warning with the download button still in the header. Checked in the Docker HA with Playwright Chromium: webm, H.264 mp4 and mkv play; avi has no Open; an MPEG-4 Part 2 mp4 shows the message; no console errors.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Videos play in the panel: click one, or Open in its menu, for any format the browser can play; others download as before. No backend change: the existing download view serves the video with Range support.
<!-- SECTION:FINAL_SUMMARY:END -->
