---
name: release
description: Publish a new release of HOI4 Mod Manager (tag, wait for the Windows build, check the GitHub Release). Use only when the user asks to release.
disable-model-invocation: true
argument-hint: "[version, e.g. v1.16]"
---

# Release HOI4 Mod Manager

The version comes only from the git tag: CI passes it to the build as `APP_VERSION`. Nothing in the code is bumped. Releases are published by `.github/workflows/windows.yml` when a `v*` tag is pushed. Needs the `gh` CLI, signed in.

## 1. Check `main` is ready

```bash
git fetch origin main --tags
git status                      # nothing uncommitted
git log origin/main -1 --oneline
gh run list --branch main --workflow "Windows build" --limit 3
```

Stop if the newest run on `main` isn't green, or if there are open pull requests the user meant to include (`gh pr list`). Tell the user instead.

## 2. Pick the version

```bash
git tag --list "v*" --sort=-v:refname | head -3
```

Use `$ARGUMENTS` if given. Otherwise propose the next one: a minor bump (`v1.15` → `v1.16`) for new features, and ask the user. Tags use a **lowercase v** and two parts (`v1.16`) unless the user says otherwise.

## 3. Release notes

Draft a short list of what changed since the last tag, in plain words for players (`git log <last tag>..origin/main --oneline`). The workflow writes the download instructions itself; these notes are added after it publishes.

## 4. Confirm, then tag

Show the user the commit, the version and the notes, and ask before pushing. A pushed tag publishes a public release.

```bash
git tag -a vX.Y origin/main -m "HOI4 Mod Manager vX.Y"
git push origin vX.Y
```

## 5. Watch the build

```bash
gh run list --workflow "Windows build" --limit 1
gh run watch <run id> --exit-status
```

If it fails, show the failing step (`gh run view <id> --log-failed`). Don't delete or move the tag without asking.

## 6. Check the release and add the notes

```bash
gh release view vX.Y --json assets,url --jq '.url, .assets[].name'
```

Both `HOI4ModManager.exe` and `HOI4ModManager.exe.sha256` must be there. Then add the notes below the workflow's text:

```bash
gh release view vX.Y --json body --jq .body > notes.md   # append "## What's new" and the list
gh release edit vX.Y --notes-file notes.md
```

Finish with the release link, and update `docs/IDEAS.md` if it tracks what shipped.
