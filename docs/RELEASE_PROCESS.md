# Release process — MK AutoApply

MK AutoApply and MK Gmail Handler share one synchronized release series
(**v1.0.0** baseline: 2026-12-15, 12:51:02 PM IST / `2026-12-15T12:51:02+05:30`,
Asia/Kolkata). Each product keeps its own repository and releases independently, but
official version numbers are coordinated with the owner.

## Rules

1. **One authoritative version source:** the repo-root `VERSION` file. Everything else
   (README badge, `web/package.json`, website structured data, snapshot, CLI banner) is
   derived from it and checked by `scripts/ops/version_sync.py --check`.
2. **Increment only for a completed, tested release** — exactly `+0.0.1`
   (`1.0.0 → 1.0.1 → 1.0.2 …`). Never bump per commit.
3. **Never rewrite Git history or overwrite existing tags.**
4. A synchronized release with no functional change in this repo is still a tested
   maintenance release, explicitly documented as having no functional changes. Never
   invent improvements to match a version number.
5. Urgent security fixes may ship ahead of the shared number — document the exception and
   reconcile at the next shared release.
6. Keep the repository free of private data (`profile.json`, `answers.json`,
   `applications.csv`, `resumes/`, `user_data/`, `logs/`, `.env*`).

## Checklist for a release

```bash
# 1. Verify working tree, tests, version parity
git status --short
.venv/bin/python -m unittest discover -s tests

# 2. Bump the version (+0.0.1) and sync derived references
.venv/bin/python scripts/ops/version_sync.py --bump

# 3. Update CHANGELOG.md — add the new `## [x.y.z] — YYYY-MM-DD` section at the top
#    (the website release history is parsed from these headings).

# 4. Rebuild website snapshot + bundle
.venv/bin/python scripts/web/build_web_data.py
(cd web && VITE_BASE=/mk-autoapply/ npm run build)

# 5. Version parity must pass
.venv/bin/python scripts/ops/version_sync.py --check

# 6. Commit and push main
git add -A && git commit -m "release(vX.Y.Z): <summary>"
git push origin main

# 7. Deploy the website (GitHub Pages, gh-pages branch)
git fetch origin gh-pages -q
WT="$(mktemp -d)" && git worktree add --detach "$WT" origin/gh-pages
rm -rf "$WT/assets" "$WT/index.html" "$WT/robots.txt" "$WT/sitemap.xml" "$WT/og-image.png"
cp -R web/dist/. "$WT/" && touch "$WT/.nojekyll"
(cd "$WT" && git add -A && git commit -m "deploy: vX.Y.Z" && git push origin HEAD:gh-pages)
git worktree remove --force "$WT"

# 8. Tag and create the GitHub release (after verification)
git tag -a vX.Y.Z -m "MK AutoApply vX.Y.Z — <title>"
git push origin vX.Y.Z
gh release create vX.Y.Z --title "MK AutoApply vX.Y.Z — <title>" --notes-file <notes.md>
```

## Release notes should contain

- The release title, e.g. `MK AutoApply v1.0.0 — Synchronized Product Baseline`.
- For v1.0.0: the official synchronized baseline timestamp
  (`2026-12-15T12:51:02+05:30`) **and** the actual release timestamp (recorded
  separately).
- What changed, what was verified (test count, build, live checks), and remaining known
  limitations. Do not claim production readiness for untested features.
- For v1.0.0: the historical series transition (pre-baseline `2.x` tags and releases are
  preserved; `v1.0.0` starts the synchronized series with MK Gmail Handler).

## Version history note

- Pre-baseline series: `v2.0.0`, `v2.1.0`, `v2.1.5` tags/releases and CHANGELOG entries
  `2.0.0 … 2.2.2` are preserved.
- Synchronized series starts at **`v1.0.0`** (2026-12-15). Subsequent releases: `1.0.1`,
  `1.0.2`, …
