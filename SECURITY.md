# Security Policy

## Reporting a Vulnerability

Please do not report security vulnerabilities through public GitHub issues.

Use GitHub Private Vulnerability Reporting for this repository to disclose vulnerabilities privately.

Include:

- a short description of the issue
- affected configuration, environment, or version
- reproduction steps or a proof of concept, if available
- expected impact

## Supported Versions

Security fixes are provided for the current `main` branch and the latest release line.

## Dependencies

With every release, compare the versions in `requirements/production.txt` with the installed
ones and with the current advisories. The lowest fixed version of one advisory can still be
affected by another, so check the target version itself. A state that cannot be determined
stays open and is reported as such.

Open without a fixed release (2026-12-26): Pillow GHSA-rr9w-vmjp-9cg9, see
`docs/deploy/dependency-updates.md`.
