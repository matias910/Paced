# Paced — Proposed backend project layout

Illustrative target, not directories to scaffold immediately. Keep shared utilities small; add files when a use case actually needs them.

```text
paced/
  frontend/                         # React + Vite, JavaScript
  backend/
    manage.py
    pyproject.toml                  # proposed Python tooling entry
    config/
      settings/
        base.py
        development.py
        test.py
        production.py
      urls.py
      wsgi.py
      asgi.py
    apps/
      accounts/
      categories/
      tasks/
        recurrence/                # Tasks-owned subpackage, not a separate Django app
      reminders/
      core/
        workspace/                 # Cross-domain read composition; no domain tables
        common/
          api/                     # Error mapping, headers, response policy
          security/                # Technical principal/fence helpers
          persistence/             # Lock helpers, idempotency candidate
          time.py
          tokens.py
    orchestration/
      category_lifecycle.py
      task_recurrence.py
      account_lifecycle.py
    tests/
      unit/
      integration/
      api/
      concurrency/
      contract/
  docs/
  .github/workflows/
```

Within a persisted Django domain app, introduce files as needed:

```text
apps/tasks/
  apps.py
  models.py
  migrations/
  selectors.py
  services.py                      # application use cases (or a services/ package)
  domain/
    rules.py                       # pure types and business functions
  api/
    serializers.py
    views.py
    urls.py
```

Within the Tasks domain, recurrence code separates calendar generation, identity/provenance, scope evaluation, effective projection and validation into pure units when complexity warrants; persistence translation remains in selectors/private writes. Workspace has no migrations or domain tables: read services delegate to owner-scoped selectors. Accounts has dedicated credential, session, recovery, and deletion use cases; orchestration handles domain cleanup with its exclusive account fence. Reminders owns configuration only until Phase 05.9 specifies delivery.

Coordinators depend on domain service entry points and selectors; domain rule code should not import routes, serializers, or coordinators. API adapters may import coordinators. Keep dependencies acyclic; no mandatory interface for every ORM model. Use explicit configuration boundaries for deployed settings, not development defaults. Dependency versions, Docker runtime and environment setup are Phase 05.10/implementation choices. Choose actual package/layout names when implementing; this is a guide, not a generator.
