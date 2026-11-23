---
entities:
  machine: isolate
  model: isolate
  part: tag
types:
  fact: "{content}"
  fix:
    content_template: "{symptom} -> {steps}"
    fields: {symptom: str, steps: "list[{cause: str, action: str}]", outcome: str}
    require: {outcome: solved}
    scopes: [workspace]
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true
    keys: {model: "make and model", seal: "seal", bearing: "bearing", coupling: "coupling"}
    scopes: [workspace]
  profile:
    keyed: true
    keys: {role: "job role", shift: "usual shift", expertise: "machines they know"}
    scopes: [user]
areas:
  pumps: Centrifugal pumps
  compressors: Screw compressors
---
Plant assistant used by the F3 to F5 tests.
