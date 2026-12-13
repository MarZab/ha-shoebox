# Changelog

All notable changes to Shoebox are listed here. Versions follow [Semantic Versioning](https://semver.org/); pre-releases use Home Assistant's style (`1.0.0b1`, `1.0.0rc1`).

## 0.7.0

- **Videos**: videos in your media folders now show in the panel alongside pictures, with a poster
  and playback, served at the size and format each viewer can handle.
- **Lossless video editor**: rotate a video, and trim its start and end, without re-encoding —
  both are written into the file's own metadata (the display matrix and the edit list), so they
  keep full quality and can be undone later. Trimming keeps a Live Photo's hero frame on the same
  moment.
- **Live Photo hero frame**: choose which frame a Live Photo shows as its still, set losslessly
  through the clip's edit-list dwell.
- Pictures now go through the kit's shared imaging pipeline: rendered to size, correctly rotated,
  and cached under `.cache/shoebox/`.
- Built on ha-integration-kit v2026.12.2.1 (Home Assistant 2026.12.2).

## 0.6.0

- **Who may view and edit**: share folders with people. Each person may *view* or *edit* any folder and everything in it, or every media folder, set in the panel with the people icon. Lists, search, pictures, downloads, uploads and every action follow it; the panel shows only what they may see, and is in every user's sidebar once a folder is shared with someone who is not an admin (only admins have it until then, as before). After the update admins (every admin user) and automations may change everything, as before, and nobody else sees anything until you share. Someone with a folder further down sees only the way to it.
- A user without the right gets *403 Forbidden* from Shoebox's picture, upload and download addresses instead of *401*, which Home Assistant counted as a failed login (a "Login attempt failed" notification and a step towards an IP ban).
- A renamed or moved folder keeps who may view and edit it, and so do the folders in it; a deleted one takes their grants with it.
- Deleting the integration also removes its grants and its whole cache folder (`.cache/shoebox/`); the media files stay.
- The panel is built on Home Assistant's own buttons, switches, fields and dialogs, so it looks and behaves like the rest of Home Assistant (theme, dark mode, focus and hover).
- **Diagnostics** no longer hold the names of your media folders, rotation patterns or the pictures rotations show: they count them instead (folders, patterns, pictures, cache use).
- Rotation state saved by a newer Shoebox keeps what that release added; a file from a newer major version stops Shoebox with a message instead of being written over.
- Fields a newer Shoebox adds inside a rotation's saved state are kept and written back with that rotation, not dropped.

## 0.5.0

- **Requires Home Assistant 2026.12 or newer.**
- HACS installs Shoebox from the release's `shoebox.zip`, which carries the built panel.
- If the panel's files are missing, Shoebox says so and asks to reinstall it, instead of showing an empty panel.

## 0.4.0

- **Videos play in the panel**: click one, or **Open** in its menu. Any format your browser can play opens (MP4 and WebM everywhere, `.mov`, `.mkv` and others in some browsers); a video that does not play says so and can be downloaded.

## 0.3.0

- **Preview** in the picture viewer and a picture's menu: every device URL option on one picture, with a live preview and the parameters to copy.
- The device URL can prepare pictures for e-paper and other limited displays: palettes (black and white, greys, 6 and 7 colour e-paper, or your own colours), dithering, PNG or BMP, and contrast, saturation and brightness.

## 0.2.1

- iPhone photos saved as JPEG with an HDR gain map or depth map (MPO) can be turned and cropped; the extra images in them are kept.

## 0.2.0

- With only one media folder chosen, the panel opens it directly, as Home Assistant's media browser does.
- Reloading Shoebox (after changing options or rotations) no longer breaks an open panel.
- Release notes on GitHub, which HACS shows when updating, come from this changelog.

## 0.1.0

The first release.

- Media folder management: folders, upload, move, rename, delete, rotate and crop.
- Works on one or more of Home Assistant's media folders, chosen at setup; paths start with the folder's name, such as `local/Family/beach.jpg`.
- Text files open read-only in the panel; any file can be downloaded.
- Rotations: rotating pictures from the media folder, with an image entity and a Next button per rotation.
- A rotation shows the pictures of all its patterns; patterns starting with `!` leave pictures out.
- Rotations can shuffle: every picture once per round, in random order.
- A sized picture URL per rotation for devices such as ESPHome displays. ESPHome opens it with the image entity's own access token, without a long-lived token.
- Rotations in Home Assistant's media browser, for media players and Chromecast.
- Diagnostics, and English and Slovenian translations of the integration and the panel.
