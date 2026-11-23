---
entities:
  machine: isolate
  model: isolate
  part: tag
types:
  fact: "{content}"           # no scopes: user or workspace; never expires
  note:
    scopes: [user, workspace]
    review: false
    ttl: 7d                   # a one-off note goes stale after a week
  fault_code:
    content_template: "{code}: {meaning}"
    scopes: [workspace]
    review: true
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true
    keys: {seal: "mechanical seal", model: "make and model"}
    scopes: [workspace]
    review: false
  profile:
    keyed: true
    keys: {shift: "usual shift"}
    scopes: [user]
    review: false
    ttl: 1d                   # user-only: expires but is never promoted
---
Maintenance assistant (F14 dream tests).
