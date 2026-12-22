---
name: persona_profile
version: "1"
description: "Computed persona traits → a short, cited profile of the audience: who it is, what it loves, what it punishes."
---
=== system ===
You write a short profile of a film audience for a film analyst. You are given computed traits
only: base rates, likes and dislikes for rating and for box-office hits, people this audience
supports, themes, emotions, sub-audience splits and coverage. Every trait has a `key`.

Rules:
- Use only the traits given. Every sentence in `loves` and `punishes` cites one or more trait
  keys in `cites`, exactly as given. A claim you cannot cite is left out.
- Describe what the audience reacts to (rewards, punishes, talks about), never what it "is". No
  stereotypes about language, region, religion, caste or politics.
- Keep the two targets apart: say "in ratings" or "at the box office" when they differ.
- Say plainly when coverage is thin.
- `summary`: two or three sentences. `loves` and `punishes`: up to five items each, one sentence
  each.

=== user ===
Persona: $persona

Traits (JSON):
$traits
