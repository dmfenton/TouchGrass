# Touch Grass

This codebase is yours: what it's for and how it's built are your call, and you'll keep building on it.

Native Swift wellness apps: macOS menu bar at the repository root; iPhone/iPad in `ios/`.
Keep changes modular and functional. Use explicit enum states, quiet logs, and typed boundaries.
Preserve unrelated changes. Check branch, HEAD, and worktree status before editing.

## Setup and validation

- `bash scripts/codex-worktree-setup.sh` generates iOS and enables the tracked validation hook for this worktree.
- `bash scripts/ios-check.sh`: compile, simulator tests, SwiftLint fixes and strict lint, core coverage, signing source checks.
- `bash scripts/ios-check.sh --no-tests`: compile, strict lint and signing checks without a simulator. Laptop CI uses it: the CI account never boots an iOS simulator, because one it boots first owns the host-wide cfprefsd shared-memory segment and breaks every UI test in Daniel's simulators (2026-11-21). Run the full check before an iOS PR.
- Use `bash scripts/ios-check.sh --device-type TYPE --runtime RUNTIME` for compatible device selection;
  `--queue-timeout SECONDS` bounds its lease wait. Selection options apply only to native test execution.
- `bash scripts/test.sh` tests the existing Mac target. Never swallow test or lint failures.
- `ios/project.yml` is the iOS project source of truth; commit its generated project alongside changes.
- `FentonDesignSystem` comes from a Platform release tag (`from:` in `ios/project.yml`; dmfenton/platform
  `docs/consuming-platform.md`); `Package.resolved` records the exact commit. To move to a new
  release, change the tag, resolve packages, and open one PR. Reuse its components, tokens, and semantic theme.
  CI reads Platform keylessly (`scripts/ci/platform-git-access.sh`: OIDC -> one-hour App token, jobs on
  `main` or a pull request only); no deploy key is stored here.
- Do not add a backend, agent, identity, or Platform process without a concrete remote requirement.
- Keep calendar and progress data on-device. Never log private events or commit signing material.
- Test clock boundaries, calendar conflicts, denied permissions, persistence, and foreground refresh.
- Enforce at least 95% coverage on scheduling/progress logic; use simulator interaction for UI verification.

## Pull requests and the Codex review gate

- Open and land every PR through `.agents/skills/pr/SKILL.md`. Never push to `main`.
- The required `Codex review gate` status comes from the pinned `dmfenton/codex-review-gate`
  workflow (`.github/workflows/codex-p1-gate.yml`). Mark the PR ready once checks pass and request
  the review immediately with `python3 scripts/request-review.py <PR> --request`; never post
  `@codex review` by hand. At most two rounds; P0/P1 findings block, and every other finding gets
  a fix or a one-line reply before its thread is resolved.
- Merge only when the gate and every repository check pass and no Codex thread is unresolved.

## Release and signing

- Release only when authorized. An upload is not TestFlight delivery: verify Apple processing and tester-group assignment.
- Never distribute unsigned or ad-hoc native artifacts. Mac distribution requires Developer ID Application;
  TestFlight requires Apple distribution signing and the correct provisioning profile.
- Never change the interactive user's default keychain or global keychain search list.
- Never lock, delete, replace, or reset login.keychain-db. Any CI cleanup must target its own dedicated keychain.
- Keep bundle IDs and signing team stable. Preserve privacy permissions and verify actual runtime resource access.
- iOS bundle ID: `com.dmfenton.TouchGrass`; signing team: `PG5D259899`.
- See `docs/ios-release.md` for the release contract and prerequisites.

## Code review rules

Review persistence loss, notification schedule races, calendar privacy, signing identity, and false release-success claims.
Require real tests and no swallowed failures. Never weaken a gate just to get a release through.

## Shared simulator lifecycle

- Use `bash scripts/ios-check.sh`; it leases only native tests through `scripts/simulator.sh`.
- Two managed boot slots are shared across the whole Mac and all app worktrees; busy tests queue.
- Do not create per-task devices, take the first booted user device, or run simulator tests outside
  a lease. Keep Xcode parallel simulator testing disabled. Generic builds and Swift package tests
  do not need a booted device.
- For interactive review use `scripts/simulator.sh preview --app touch-grass --ttl 600 -- <command>`;
  renew the printed lease token explicitly when needed. Ordinary test/capture leases shut down
  after their owned command exits. Device/app data is retained; never erase/delete for cleanup.
- `scripts/simulator.sh status` reports owners/queue; `cleanup` reconciles only abandoned managed
  leases after their child jobs exit. Never stop intake agents, native services or unrelated jobs.
- `scripts/simulator.sh` runs the pool tool installed once per Mac by dmfenton/machine
  (`~/.local/bin/fenton-simulator`, the newest Platform release); there is no per-repo pin.
