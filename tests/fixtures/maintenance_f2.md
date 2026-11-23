---
strict: true
entities:
  machine: isolate        # P-101 and P-102 never merge
  model: isolate
  part: tag
types:
  fix:
    content_template: "{symptom} -> {steps}"
    fields: {symptom: str, steps: "list[{cause: str, action: str}]", outcome: str}
    require: {outcome: solved}
    scopes: [workspace]
    review: true          # a lead approves every fix
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true           # an unknown key, such as a vibration reading, is refused
    keys:
      model: "make and model, e.g. Grundfos CR-32"
      seal: "mechanical seal make and type"
      bearing: "bearing reference, e.g. 6205"
      coupling: "coupling type"
      motor: "motor rating or make"
      location: "line, area or building"
    scopes: [workspace]
  profile:
    keyed: true
    keys: {role: "job role", shift: "usual shift", expertise: "machines they know"}
    scopes: [user]
    review: false         # the user's own profile, active at once
areas:
  pumps: Centrifugal pumps, seals, bearings
  compressors: Screw and piston compressors
---
Maintenance assistant. Keep a `fix` only when the conversation shows the action
solved the symptom (set outcome to "solved"); a guess or a step that did not help
is not a fix. Keep stable facts about a machine as `machine_fact`. Keep the
technician's role and expertise in `profile`. Never keep greetings, questions or
readings that only describe the moment.
