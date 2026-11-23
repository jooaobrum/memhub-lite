---
entities:
  machine: isolate
  model: isolate
  cell: isolate         # after model in memory.md, before it alphabetically
  part: tag
types:
  safety:
    scopes: [workspace]
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true
    keys: {model: "make and model", seal: "seal"}
    scopes: [workspace]
    review: false
  fix:
    content_template: "{symptom} -> {steps}"
    fields: {symptom: str, steps: "list[{cause: str, action: str}]", outcome: str}
    require: {outcome: solved}
    scopes: [workspace]
    review: true
  known_issue:
    scopes: [workspace]
  note:
    scopes: [user, workspace]
    review: false
---
Plant assistant used by the F11 page tests: types in page-section order.
