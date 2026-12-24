# Security

Shoebox reads and changes files on the Home Assistant host. These are the rules that keep that safe, and where they are enforced.

## Everything stays in the chosen media folders

Every path from outside (actions, WebSocket commands, views, uploads) starts with the name of a media folder. `Library.locate` refuses names of folders Shoebox was not given and the top level itself, then `media.resolve` keeps the rest below that folder:

- A path is taken as given: spaces around it are part of a name, so `a.jpg ` never stands for `a.jpg`.
- `..` is refused outright, and so is a NUL byte.
- An absolute path must lie below one of the chosen media folders.
- A path that is itself a symbolic link is refused, since deleting or moving it would act on its target.
- Symbolic links in the folders on the way are followed, and the real result must still be below that media folder.

A media folder itself cannot be created, renamed, moved or deleted. Listings skip hidden names and symbolic links. Home Assistant's own security filter answers some suspicious URLs (such as `../` in a query) with 400 before Shoebox sees them.

## Nothing is overwritten by accident

- Uploads stream into a hidden temporary file in the target folder, then take the first free name (`photo.jpg`, `photo-1.jpg`, ...). The name is claimed with `O_CREAT | O_EXCL`, so two uploads never get the same name and an existing file is never replaced.
- Move and rename refuse an existing target. The target name is claimed first, with an empty file or folder created exclusively, and the move replaces only that; something arriving under the same name at the same moment is never replaced.
- A move to another file system copies into a hidden folder (`.move-…`) next to the target first. Only a complete copy, written to the disk (`fsync`, where the file system offers it), gets the target's name, and only then is the original removed: what was copied, and nothing else. A file added to the original, or changed in it, while it was copied stays where it was, with a warning in the log; the move itself succeeded. An upload under way in the folder ends there too and is not copied. A `.move-…` folder left by a crash is never removed by Shoebox: the log names it once when a listing comes across it. If copying fails, the copy is taken away and the original stays; if removing the original fails, the complete copy stays too.
- Names that start with a dot are refused for new folders and renames, and nothing is created in, moved into or uploaded to a hidden folder: no listing would show it.
- Turning and cropping rewrite the file through a temporary file and an atomic replace, keeping its permissions; a crash leaves the old file. An editor save that turns and crops is one write, so a crop that fails leaves no turn behind. Video edits do the same.
- Changes to one file run one after the other, and wait for a move, rename or delete of it or of a folder above it: no edit is lost, and none brings back a file that was moved or deleted in Shoebox meanwhile.
- Error messages name files by their path in the media folders, never by where they are on the host; paths in the messages of the system or of ffmpeg are replaced the same way.

Delete is final; the panel asks first.

## Who may do what

| | Who |
|---|---|
| `shoebox.list` | lists only what the caller may see |
| `shoebox.create_folder`, `rename`, `delete`, `rotate`, `crop` | *edit* on the folder the file or folder is in |
| `shoebox.move` | *edit* where it is and where it goes (also in another media folder) |
| Panel | admins in the sidebar, every user once a folder is shared with someone who is not an admin; it shows only what their grants give |
| WebSocket `browse`, `search`, `info` | *view* (listings leave out what the user may not see; search counts only what they see towards its 100 results) |
| WebSocket `folders` (Move's targets) | lists only folders the user may change |
| WebSocket `video-stills`, `video-poster` | *view* |
| WebSocket `edit`, `video-edit`, `video-rotate`, `video-trim` | *edit* |
| Render and video views (the panel's pictures and videos) | *view*, also through signed URLs (signed for that user) |
| Upload view | *edit* on the folder |
| Download view (original files) | *view*, also through signed URLs |
| Who may view and edit (`shoebox/grants`, `shoebox/grants/set`) | admins (every grant), and whoever may *edit* a folder (its grants and those below it); saving refuses a folder they may not change, before anything changes |
| Options and rotations | administrators (Home Assistant's settings) |
| Device view (`/api/shoebox/image/<entity_id>`) | any logged-in user or long-lived token, or the image entity's own access token (`?token=`), which opens only that rotation |
| Media source view (`/api/shoebox/media/...`) | any logged-in user, also through URLs Home Assistant signs for media players |

### Grants

Who may do what is a table of grants (ha-integration-kit's `grants` feature, `_kit/access.py`, kept in `.storage/shoebox.access`): who (a person, *everyone* logged in, *admins*: every admin user at the time of asking, *automations*: calls without a user, a voice satellite), a level, and where: a folder. Shoebox uses two levels: *view* (`read`) and *edit* (`edit`); the kit's middle level (`control`) gives nothing more than *view* and the editor does not offer it. The folders are `folder:local` (a media folder and everything in it), `folder:local/Family/2025` (any folder and everything below it) and `folder:*` (every media folder); the grants on a folder and on every folder above it apply. A file or folder belongs to the folder it is in, so renaming, moving or deleting a folder is a change in the folder above it. Someone with a grant further down may open the folders on the way to it, and sees in them only that way. Paths are checked after they are resolved (links followed, absolute paths), so another spelling cannot reach another folder. An edit, move, rename or delete that had to wait for another change is checked again when it is its turn, a move at both ends: another folder may have taken the place of the one it was asked for.

Nothing granted is refused, admins included. A new install (and the first start of this version) has *edit* on `folder:*` for admins and automations, which is what Shoebox allowed before grants; removing every grant stays so. Admins may always change grants, so an admin who gave everything away can give it back. Every change is logged with who made it.

Refusals in the views answer **403**, not 401: Home Assistant counts a 401 as a failed login, notifies "Login attempt failed" and bans the address after too many; a logged-in user without the grant did not fail to log in. Errors that happen before a user is known (no or a wrong token) stay Home Assistant's 401.

The device and media source views serve only pictures of rotations, prepared: never other files, and never the original file. The device view serves a rotation's current picture, which every user also sees through its image entity. The media source view serves **every picture a rotation's patterns select**, because the media browser lists them all: a rotation makes its pictures visible to every user. Folders no rotation selects follow the grants.

## URLs and tokens

- The panel's picture URLs are signed for the user's connection and expire after an hour.
- Devices that talk to Home Assistant, such as ESPHome, use the image entity's own access token: the one in its `entity_picture` attribute, which Home Assistant changes every 5 minutes and keeps the last two of. The device view checks it exactly as Home Assistant's image proxy does, and it opens only that entity's picture, nothing else. Anyone who can read the entity's attributes can read the token; that is everyone who can see the entity anyway.
- Refusals follow Home Assistant's image view: a wrong or expired token gets `403` and does not count as a login attempt; a wrong `Authorization` header gets `401` and counts towards an IP ban; an unknown entity gets `403` too, and `404` only when the caller is logged in, so the URL does not reveal which entities exist.
- The token is in the URL, so Shoebox logs no URLs of the device view. Home Assistant itself logs the URL of a refused login (`401`), as it does for its image proxy; ESPHome logs it at debug level, which the documented configuration turns off.
- Other devices use a long-lived access token in the `Authorization` header. A token carries all of its user's rights, so the docs recommend a user without admin rights for devices; deleting the token locks the device out.

## Uploads

Only files the browser declares as pictures, video or audio are accepted, up to 200 MB. File names are reduced to their last part, without control characters or leading dots.

## Pictures from elsewhere

A picture in a media folder may come from anywhere: an upload, a network share, a phone backup. Preparing one is bounded: pictures above 50 megapixels (after JPEG's reduced decoding) are refused before they are decoded, metadata is read only from the start of a JPEG, XMP above 256 KB is ignored, and the crop is parsed without patterns that backtrack. The media view checks the one picture asked for against the rotation instead of walking the folders.

The device URL accepts any size from 1 to 4096, because displays need their exact size. Each size is prepared once and cached, so a logged-in user who asks for many different sizes keeps the preparing busy and pushes other pictures out of the cache. Give devices their own user and token, or the image entity's token, as for any Home Assistant API.

Python cannot stop a regular expression inside a match, and nothing else in Home Assistant runs meanwhile. So the pattern given to `shoebox.list`, and a rotation's patterns when they are saved, are first tried on the same paths in a process of their own, which the system ends after a second of processor time; such a pattern is refused. Globs with at most three stars, at most one of them a `**`, are fast on any path (milliseconds) and skip this. When the process cannot be run, the pattern is refused with a message that says so. Saved rotation patterns (entered by admins) are not tried again at each step: one that backtracks badly can still stall Home Assistant when files with other names arrive after it was saved.

## The cache

The cache folder holds only files Shoebox made. Eviction and clearing remove only names that match its own pattern (64 hex digits and `.jpg`, or its temporary files, which include the copies of videos being played).

## Logs and diagnostics

Logs name the user and path of uploads at INFO. Diagnostics contain no folder or file names and no rotation patterns: they count them.
