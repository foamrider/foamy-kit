# Working on foamy-kit

- Edit shared components and tooling here. Sync the affected plugin checkouts
  with `./sync.sh <plugin>...` and verify them with `./check.sh <plugin>...`.
- Use [the plugin list](README.md#plugins) to find each checkout. Read its
  own AGENTS.md before changing plugin-owned files.
- Run `tests/validate.sh` before proposing a change. See
  [Tooling](README.md#tooling) for selectors and [DESIGN.md](DESIGN.md) for UI rules.
- When fixing paste, exercise the plugin gesture and Qt's direct assistive
  paste separately. Preserve inline typing, assistive editing and live search.
- Branch from `dev`, merge into `dev`, then promote its tested tree to `main`.
  Submit the exact `main` commit and check the registry before reporting publication.

<!-- foamy-kit review: begin; managed by foamy-kit sync.sh, edit outside this block -->
## Code review

Follow [REVIEW.md](REVIEW.md) when reviewing or preparing a change. It is the
shared Foamy review standard, synced from foamy-kit. The rest of this file
adds repository-specific rules.

Before you add or change a test, read its section 6, "Test the behavior": a
test must fail when something a user or another component relies on breaks,
and you must have seen it fail.
<!-- foamy-kit review: end -->
