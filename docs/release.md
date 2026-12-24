# Release

Shoebox is released through HACS: a release is a Git tag and a GitHub release with `shoebox.zip`, the integration with its built panel (the panel's built files are not in Git; `hacs.json` has `zip_release`, so HACS installs the zip).

## Versions

- The version is in `custom_components/shoebox/manifest.json` and nowhere else.
- Versions follow Home Assistant: `2026.12.3` is the first release built and tested with Home Assistant 2026.12.3, `2026.12.3.1` the next one before the move to a newer Home Assistant. Versions up to 0.7.0 were numbered on their own.
- The oldest Home Assistant that Shoebox supports is a setting of its own, in `hacs.json`.

## Releasing

Releases go through a pull request (`release = "github-pr"` in `kit.toml`).

1. Make a branch `release-<version>` off `main` with everything the release brings. `main` gets nothing between releases.
2. Its last commit is named exactly `Release v<version>`: the version in `manifest.json`, and one section `## <version>` in `CHANGELOG.md`, which becomes the release's text (HACS shows it when people update). Run `mise run check` on it.
3. Open the pull request; its CI runs the `ci:*` checks. Merge it with **Create a merge commit**: a squash or rebase loses the commit that names the release.
4. The merge does the rest in one run (`release-on-merge.yaml`): it tags `v<version>` on the merge commit, and `release.yaml` builds the panel into `shoebox.zip` and creates the GitHub release with it.

Only a merge that brings a `Release v<version>` commit is tagged: other pushes to main release nothing. `mise run release <version>` can make the branch and that commit when everything else is on `main` already. `ci.yaml` runs every `ci:*` task on pushes to main and pull requests, and HACS's validation on pushes to main; run it by hand (Actions, **Run workflow**) to check against new rules without a push.

HACS offers pre-releases only to users who enable beta versions for the repository. A bad release is fixed with the next version; tags are never moved or deleted.

## HACS default catalog

To be listed in HACS without adding a custom repository, the repository needs: passing hassfest and HACS validation, a full GitHub release, the MIT license, the brand icon (`custom_components/shoebox/brand/`), a description, topics and issues enabled. Then a pull request to [hacs/default](https://github.com/hacs/default).
