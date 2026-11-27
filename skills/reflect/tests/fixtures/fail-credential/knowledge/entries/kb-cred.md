---
id: kb-cred
title: entry with a credential-shaped string
type: environment
ver: 2026-01-01
conf: measured
---

FACT: the staging config once shipped with password=hunter2 hardcoded, a fake placeholder value.
WHY: exercising the credential-shaped-string lint scan.
DO: never store a real credential in an entry; point at the secret manager instead.
EV: synthetic fixture, tests/run.py must-fail case 7. Fake value only, never a real secret.
