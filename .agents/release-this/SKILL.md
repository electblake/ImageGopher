---
name: release-this
description: Publish a new ImageGopher GitHub release with the Windows setup executable. Use when the user requests publication. For installer-only requests use build-this.
---

# Release This

Run each step from the project root in PowerShell.

1. Use [@GitHub](plugin://github@openai-curated-remote) to confirm `electblake/ImageGopher` and review changes on `main` since the previous release. Check the local branch and pending changes with `git status --short --branch`. Release from clean, up-to-date `main`.
2. Set `$version` to the requested SemVer string or determine the next version from the unreleased changes. Run `uv version $version --no-sync` to update `pyproject.toml` and `uv.lock`.
3. Use `$keepachangelog` to move all Unreleased entries into `## [X.Y.Z] - YYYY-MM-DD` with the new version and today's date. Leave `## [Unreleased]` first. Set `$notes` to the new section's Markdown body only.
4. Run [`$build-this`](../skills/build-this/SKILL.md). Set `$installer = "dist/ImageGopher-$version-Setup.exe"` and verify the built file with `Get-Item -LiteralPath $installer`.
5. Commit the release files, push the commit and tag, then **publish** the release with the installer attached.

   ```powershell
   $repo = "electblake/ImageGopher"
   $tag = "v$version"
   git add -- pyproject.toml uv.lock CHANGELOG.md
   git commit -m "Release ImageGopher $tag"
   git tag $tag
   git push --atomic "https://github.com/$repo.git" main "refs/tags/$tag"
   gh release create $tag $installer --repo $repo --verify-tag --title "ImageGopher $tag" --notes $notes
   ```

6. Run `gh release view $tag --repo $repo --json url,isDraft,tagName,assets`. Verify the published tag, non-draft status and installer name and size. Return the release and installer download links.
