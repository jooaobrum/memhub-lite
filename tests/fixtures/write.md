---
entities:
  machine: isolate
  model: isolate
  part: tag
types:
  safety:
    scopes: [workspace]
    review: true
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true
    keys: {model: "make and model", seal: "seal"}
    scopes: [workspace]
    review: false
  fix:
    content_template: "{symptom} -> {action}"
    fields: {symptom: str, action: str, outcome: str}
    require: {outcome: solved}
    scopes: [workspace]
    review: true
  known_issue:
    scopes: [workspace]
  note:
    scopes: [user, workspace]
    review: false
  remark:
    scopes: [user, workspace]
  qualification:
    scopes: [user]
    review: true
---
Plant assistant used by the F12 write-page tests: one type per review branch (`remark` follows the project rule).
