---
entities:
  machine: isolate
  model: isolate
types:
  fact: "{content}"
  fix:
    content_template: "{symptom} -> {steps}"
    fields: {symptom: str, steps: "list[{cause: str, action: str}]", outcome: str}
    require: {outcome: solved}
    scopes: [workspace]
    review: true
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true
    keys: {model: "make and model", seal: "seal", bearing: "bearing"}
    scopes: [workspace]
    review: false
  known_issue:
    scopes: [workspace]
  profile:
    keyed: true
    keys: {shift: "usual shift", expertise: "machines they know"}
    scopes: [user]
    review: false
  qualification:
    scopes: [user]
    review: true
  preference:
    scopes: [user]
  note:
    scopes: [user, workspace]
---
Plant assistant used by the F6 review tests: one type per review rule.
