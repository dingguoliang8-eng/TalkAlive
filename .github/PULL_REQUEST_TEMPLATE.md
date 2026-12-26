## Summary

<!-- Briefly describe what this PR changes and why. Link related issues below. -->

Closes #

## Change Type

- [ ] Bug fix (`fix`)
- [ ] New feature (`feat`)
- [ ] Provider plugin addition or update (`runtime/providers/`)
- [ ] TalkAlive Studio (`/admin`) or Web Stage UI (`web/`)
- [ ] `avatar-pack` Skill / CLI or LipSync Worker (`skills/avatar-pack/`, `backends/livetalking/`)
- [ ] Documentation, tests, or CI (`docs/`, `tests/`, `.github/`)
- [ ] Breaking change (describe upgrade/migration impact below)

## Verification & Compliance Checklist

### Core Runtime & Provider Contracts
- [ ] **Clean core-only import (without `[dev]` extras)**: Verified installing core dependencies (`pip install .`) imports `PIL` and `runtime.server:create_app` without `ImportError`.
- [ ] **Provider contract CLI**: Ran `PYTHONPATH=. python3 -m runtime.providers.check --all` (exit code `0`); any new/modified provider uses declarative `BaseProvider.from_params()`, marks sensitive fields `secret=True`, and enforces SSRF/TLS guards (`validate_safe_http_url` / `validate_ws_url`).
- [ ] **SQLite migrations (if schema changed)**: Added a new numbered file under `runtime/db/migrations/NNNN_*.sql` without altering previously released migrations.

### Automated Tests & Frontend Hygiene
- [ ] **Python tests**: Ran `pytest -q -m "not slow"` (and full `pytest -v` if touching `skills/avatar-pack` video encoding or `backends/livetalking`).
- [ ] **Live Demo catalog & public copy guard** (if touching `docs/live-demo/`, `assets/`, or public demo scripts): Ran `python3 scripts/validate_live_demo_catalog.py` (exit code `0`).
- [ ] **Frontend Node.js tests**: Ran `node --test tests/test_emotion_controller.mjs tests/test_stylized_3d_frontend.mjs tests/test_demo_catalog.mjs tests/test_voice_session.mjs tests/test_admin_ui.mjs` (exit code `0`).
- [ ] **Static cache `?v=` consistency** (if modifying `web/` HTML/JS/CSS): Bumped `?v=` uniformly across all referencing HTML files and ES module imports, and updated assertions in `tests/test_admin_ui.mjs`.

### Security, Desensitization & Licensing
- [ ] **Zero model weights & runtime state**: Confirmed no `.pth` / `.pt` / `.ckpt` / `.onnx` / `.safetensors` / `.bin` weights, no `data/talkalive.db`, and no `config/talkalive.local.yaml` are included.
- [ ] **Desensitization scan**: Confirmed zero hardcoded API keys (`sk-...`), Bearer/admin tokens, local absolute host paths, internal/private IPs, or personal identifiers in tracked files.
- [ ] **Upstream attribution & license compliance**: Preserved Apache-2.0 / MIT headers and updated `NOTICE` / `THIRD_PARTY_LICENSES.md` if adding third-party code, protocol references, or non-commercial model gates.

## Test Evidence & Screenshots

<!-- Paste commands run + pass counts/exit codes, and attach screenshots/recordings for UI changes. -->

```text
# Example:
# PYTHONPATH=. python3 -m runtime.providers.check --all  -> 25/25 passed
# pytest -q -m "not slow"                                -> ... passed
# node --test tests/test_*.mjs                           -> ... passed
```
