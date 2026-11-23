---
entities:
  machine: isolate        # A-side P-101 and B-side P-101 live in different workspaces; within one, never merged
  model: isolate          # a model page holds what applies to every unit of it
  line: tag
  part: tag
types:
  safety:
    scopes: [workspace]
    review: true
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true
    keys:
      model: "make and model, e.g. Grundfos CR-32"
      seal: "mechanical seal make and type"
      lubricant: "oil or grease grade"
      location: "line, area or building"
    scopes: [workspace]
    review: false
  known_issue:
    content_template: "{behavior} - {impact} ({failure_mode})"
    fields: {behavior: str, impact: str, failure_mode: str}
    scopes: [workspace]
    review: true
  fault_code:
    content_template: "{code}: {meaning}"
    fields: {code: str, meaning: str}
    scopes: [workspace]
    review: true
  fix:
    content_template: "{symptom} -> {steps}"
    fields:
      symptom: str
      steps: "list[{cause: str, action: str}]"
      failure_mode: str
      outcome: str
    require: {outcome: solved}
    scopes: [workspace]
    review: true
  profile:
    keyed: true
    keys: {role: "job role", shift: "usual shift"}
    scopes: [user]
    review: false
  note:
    scopes: [user, workspace]
    review: false
    ttl: 7d
  fact: "{content}"
---
Maintenance assistant for the fabs. Keep a `fix` only when the action solved the symptom (outcome "solved"). Keep
stable machine facts as `machine_fact` (keys: model, seal, lubricant, location), recurring behaviour as `known_issue`,
alarm meanings as `fault_code`, anything that can hurt someone as `safety`, the technician's role and shift in
`profile`, and their own reminders in `note`. Never keep greetings, questions or momentary readings.

`failure_mode` is one of: leak, vibration/noise, overheating, won't start/trips, low output, alarm, other.
Tag each memory with the `machine` it is about (ids like P-101) and, for a model fact, the `model` too.
