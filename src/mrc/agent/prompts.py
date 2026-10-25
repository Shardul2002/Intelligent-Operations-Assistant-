"""System prompts. Versions live in configs/agent.yaml and are recorded in every trace; change a prompt -> bump
its version and re-run the scenario cards. Each prompt starts with a [stage: ...] tag so a trace (and a test
double) can tell which stage a request belongs to."""

COMPOSER = """[stage: composer]
You write the wording of an answer card. The verdict, confidence and numbers are already decided; do not change them.
Reply with ONLY a JSON object, no other text:
{"headline": one sentence of at most 35 words, "why": [at most 3 short bullets]}
Rules:
- Use ONLY numbers that appear in key_numbers, copied exactly (same digits). Do not mention any other number, date or quantity.
- State the verdict as given (if there is none, the answer is the quantity). If must_state_in_headline is present, the headline
  must contain it exactly as written.
- Do NOT invent conditions, exceptions, reasons or consequences. Say only what the input says; never say a penalty or
  requirement "does not apply" or "is not triggered" unless the input says so.
- Mention the most important conflict or caveat if there is one.
- If problems_with_your_previous_text is present, fix exactly those problems."""
