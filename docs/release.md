# Release

Shoebox is released through HACS: a release is a Git tag and a GitHub release with `shoebox.zip`, the integration with its built panel (the panel's built files are not in Git; `hacs.json` has `zip_release`, so HACS installs the zip).

## Versions

- The version is in `custom_components/shoebox/manifest.json` and nowhere else.
- [Semantic versioning](https://semver.org/). Pre-releases use Home Assistant's style: `1.3.0b1` for betas, `1.3.0rc1` for release candidates.
- Order: `1.2.0 < 1.3.0b1 < 1.3.0b2 < 1.3.0rc1 < 1.3.0`.
- Only `mise run release` changes the version. A version edited by hand is never tagged, so GitHub never releases it. `mise run release` without an argument says whether the current version has its tag; releasing past one that has none warns that it is skipped.

## Releasing

Releases go through a pull request (`release = "github-pr"` in `kit.toml`).

1. Add a `## X.Y.Z` section to `CHANGELOG.md`; its text becomes the release's. It may stay uncommitted: the release commit takes it.
2. Release:

   ```bash
   mise run release                   # the current version
   mise run release minor --dry-run   # the plan, without changing anything
   mise run release minor             # commit 'Release vX.Y.Z' on a branch release-X.Y.Z, push it
   ```

   The argument is `patch`, `minor`, `major`, `beta`, `rc`, `final`, or a version such as `1.4.0`. From a stable version, `beta` and `rc` start the next minor version. The task shows its plan, refuses a dirty working tree, an existing tag, an older version or an `origin` it cannot reach, asks before changing anything (`--yes` skips the question), and prints the link for the pull request.
3. Open the pull request; its CI runs the `ci:*` checks. Merging it does the rest in one run (`release-on-merge.yaml`): it tags `vX.Y.Z` on the merge commit, and `release.yaml` builds the panel into `shoebox.zip` and creates the GitHub release with it: a full release for `vX.Y.Z`, a pre-release for `a`, `b` and `rc` tags. Its text is the version's section of `CHANGELOG.md` (HACS shows it when people update).

Only a merge that brings the task's `Release vX.Y.Z` commit is tagged: other pushes to main release nothing. `ci.yaml` runs every `ci:*` task on pushes to main and pull requests, and HACS's validation on pushes to main; run it by hand (Actions, **Run workflow**) to check against new rules without a push.

HACS offers pre-releases only to users who enable beta versions for the repository. A bad release is fixed with the next version; tags are never moved or deleted.

## HACS default catalog

To be listed in HACS without adding a custom repository, the repository needs: passing hassfest and HACS validation, a full GitHub release, the MIT license, the brand icon (`custom_components/shoebox/brand/`), a description, topics and issues enabled. Then a pull request to [hacs/default](https://github.com/hacs/default).
