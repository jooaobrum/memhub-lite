---
entities:
  machine: isolate        # P-101 and P-102 never merge; one page per machine
  model: isolate          # a model page holds what applies to every unit of it
  line: tag
  part: tag
types:                    # in page-section order
  safety:
    scopes: [workspace]
    review: true          # a lead approves every safety line
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true           # an unknown key, such as a vibration reading, is refused
    keys:
      model: "make and model, e.g. Grundfos CR-32"
      seal: "mechanical seal make and type"
      bearing: "bearing reference, e.g. 6205"
      coupling: "coupling type"
      motor: "motor rating or make"
      lubricant: "oil or grease grade"
      location: "line, area or building"
    scopes: [workspace]
    review: false         # a stable fact is saved at once
  known_issue:
    content_template: "{behavior} - {impact} ({failure_mode})"
    fields: {behavior: str, impact: str, failure_mode: str}
    scopes: [workspace]
    review: true
  fault_code:
    content_template: "{code}: {meaning}[; first check: {first_check}]"
    fields: {code: str, meaning: str, "first_check": "str?"}
    scopes: [workspace]
    review: true
  fix:
    content_template: "{symptom} -> {steps}"
    fields:
      symptom: str
      fault_code: str?
      steps: "list[{cause: str, action: str}]"
      parts: list[str]?
      failure_mode: str
      outcome: str
    require: {outcome: solved}
    scopes: [workspace]
    review: true          # a lead approves every fix
  profile:
    keyed: true
    keys: {role: "job role", shift: "usual shift", expertise: "machines they know"}
    scopes: [user]
    review: false         # the user's own profile, active at once
  note:
    scopes: [user]
    review: false
---
Maintenance assistant. Keep a `fix` only when the conversation shows the action
solved the symptom (set outcome to "solved"); a guess or a step that did not help
is not a fix. Keep stable facts about a machine as `machine_fact`, what a model
or a machine keeps doing as `known_issue`, and what an alarm code means as
`fault_code`. Anything that can hurt someone is `safety`. Keep the technician's
role and expertise in `profile`, and their own reminders in `note`. Never keep
greetings, questions or readings that only describe the moment.

`failure_mode` is one of: leak, vibration/noise, overheating, won't start/trips,
low output, alarm, other.
