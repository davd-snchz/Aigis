# Eclipse

## Language

- Code, docs, commits (scopes included) and new issues in English; the product's language (persona, spoken and UI text) stays Spanish.

## Commits

- Make code changes as small, atomic commits: one logical change per commit, so each can be reviewed and reverted alone. Don't bundle unrelated changes.
- Write commit messages following [Conventional Commits](https://www.conventionalcommits.org/): `<type>(<optional scope>): <description>`, with type in `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `build`, `ci`, `chore`, `style`, `revert`. Mark breaking changes with `!` or a `BREAKING CHANGE:` footer.

## Agent skills

### Issue tracker

Issues live in GitHub Issues on `davd-snchz/Aigis` (use the `gh` CLI). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` + `docs/adr/`, created lazily. See `docs/agents/domain.md`.
