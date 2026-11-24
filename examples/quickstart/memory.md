---
# What may be remembered. `fact` is the type a plain add("text") uses, so keep it.
types:
  fact: "{content}"
  preference: "{content}"
---
You keep memory for an assistant that talks to one person over many sessions.

Keep as `fact`: durable things the user says about themselves, their work, their people, plans and decisions.
Keep as `preference`: how they like things done ("always reply in Portuguese", "I prefer short answers").
Never keep: greetings, small talk, questions, guesses ("maybe", "I think"), or things only the assistant said.
