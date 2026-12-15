# Supporting note: Phase 1 cutover map

## Purpose

This note executes Phase 1 of the Local Firewalla runtime buildout initiative.

It defines the concrete file map, package cutover strategy, manifest and translation impacts, test migration plan, and deletion criteria required before runtime implementation begins.

## Clean cutover decision

The runtime buildout will use a clean rename and replacement strategy.

Rules:

- do not preserve `custom_components/firewalla/` as a runtime compatibility package
- do not add import-forwarding wrappers between `firewalla` and `local_firewalla`
- do not keep duplicate test trees for both domains
- complete the package rename as a single implementation track, with removal of legacy paths in the same initiative

## Integration file map

Current scaffold to target mapping:

- `custom_components/firewalla/__init__.py` -> `custom_components/local_firewalla/__init__.py`
- `custom_components/firewalla/config_flow.py` -> `custom_components/local_firewalla/config_flow.py`
- `custom_components/firewalla/coordinator.py` -> `custom_components/local_firewalla/coordinator.py`
- `custom_components/firewalla/const.py` -> `custom_components/local_firewalla/const.py`
- `custom_components/firewalla/models.py` -> `custom_components/local_firewalla/models.py`
- `custom_components/firewalla/diagnostics.py` -> `custom_components/local_firewalla/diagnostics.py`
- `custom_components/firewalla/manifest.json` -> `custom_components/local_firewalla/manifest.json`
- `custom_components/firewalla/translations/en.json` -> `custom_components/local_firewalla/translations/en.json`

Legacy single-file API replacement:

- `custom_components/firewalla/api.py` -> replaced by `custom_components/local_firewalla/api/`

Required initial files under the new API boundary:

- `custom_components/local_firewalla/api/__init__.py`
- `custom_components/local_firewalla/api/client.py`
- `custom_components/local_firewalla/api/auth.py`
- `custom_components/local_firewalla/api/crypto.py`
- `custom_components/local_firewalla/api/exceptions.py`
- `custom_components/local_firewalla/api/models.py` when protocol-only structures justify it

Additional required file:

- `custom_components/local_firewalla/services.yaml`

## Service surface required by the cutover

The new package must include `custom_components/local_firewalla/services.yaml` from the first implementation pass.

Required initial service surface:

- `local_firewalla.pause_rule`

Expected service fields:

- rule target identifier
- duration string

## Manifest impact

The manifest update is part of the same cutover.

Required manifest changes:

- `domain` changes from `firewalla` to `local_firewalla`
- `name` changes to `Local Firewalla`
- `documentation` path should match the new repository identity
- `loggers` path must move to `custom_components.local_firewalla`
- dependency declarations must reflect `cryptography` when implementation lands

## Translation impact

Translation files move with the new domain.

Required translation changes:

- move `translations/en.json` to the `local_firewalla` package
- update config flow titles, descriptions, and service text to use `Local Firewalla`
- add service descriptions for timed pause behavior when service implementation begins

## Test migration impact

The test package layout must move in the same initiative.

Current to target mapping:

- `tests/components/firewalla/test_init.py` -> `tests/components/local_firewalla/test_init.py`
- `tests/components/firewalla/test_config_flow.py` -> `tests/components/local_firewalla/test_config_flow.py`

Additional target test files are expected during implementation:

- `tests/components/local_firewalla/test_options_flow.py`
- `tests/components/local_firewalla/test_diagnostics.py`
- `tests/components/local_firewalla/test_services.py`
- pure API tests if the repo chooses a separate test location for protocol-only modules

## Legacy path deletion criteria

The builder should remove legacy `firewalla` paths once these conditions are met:

- all imports in production code target `local_firewalla`
- manifest domain is `local_firewalla`
- config flow and test imports no longer reference `firewalla`
- translation and documentation paths reference the new domain and product name
- the old `api.py` file is fully replaced by the `api/` package

Delete at end of cutover:

- `custom_components/firewalla/`
- `tests/components/firewalla/`

This deletion is part of the accepted pristine-buildout rule, not optional cleanup.

## Builder implications

The first implementation pass should start from a single-path target:

- `custom_components/local_firewalla/`
- `tests/components/local_firewalla/`

All runtime work after the cutover should assume the legacy scaffold is gone.