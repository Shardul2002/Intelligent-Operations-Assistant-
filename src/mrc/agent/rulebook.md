# Company rulebook (version r-v1)

Policy this company applies when judging material readiness. It is not a description of the data (see the data
guides) and not a procedure: how to find things is up to you.

## Definitions
- **Usable now** = on-hand - quality hold - active reservations held for *other* projects. A project's own
  reservations stay available to it.
- **Inbound** = the *unreceived remainder* (ordered - received) of open purchase-order lines promised on or before
  the date that matters. A line with no promised date does not count.
- **Requirement** = the BOM quantity, needed by the milestone date its line is tied to.
- **Available by a date** = usable now + inbound by that date.
- **Days of cover** always states its basis. Without consumption history you may spread the requirement evenly until
  the milestone, and must call that an assumed rate, never actual consumption. Give a low-high range when inputs differ.

## When sources disagree
- On-hand stock: use the **lower** figure and keep the other as the top of a range. Quality hold: use the **higher**.
  Say both in the answer.
- Two open PO lines on the same order, material and promised date are a possible duplicate: leave the later one out of
  inbound and say so.
- Contract terms: only the governing clause applies. An amendment in force on the as-of date replaces the clauses it
  names. Never present a superseded value as current.
- A quantity with no stated unit is read in the unit of the matching ERP record, and the assumption is stated.

## Freshness
- An ERP record not updated within 7 days of the as-of date, or a physical count older than 30 days, is stale. Use it,
  but name it in the answer; it lowers confidence.

## Numbers
- Every total, unit conversion, date difference and penalty comes from a calculation tool, never from mental
  arithmetic. Units are converted only by the calculator; an unknown unit stops the calculation.
- Every figure in an answer must trace to a source record or a calculation.

## Verdicts and confidence
- **YES**: the need is met on the cautious reading. **NO**: not met even on the favourable reading. **AT RISK**: met
  only on the favourable reading. **CANNOT DETERMINE**: needed evidence is missing. A quantity question (such as a
  penalty) has no verdict; the answer is the number.
- Cautious means the lower availability and the later arrival.
- **HIGH**: every key fact is fresh and the sources agree. **MEDIUM**: a conflict settled by a rule above, or one stale
  source. **LOW**: an unresolved conflict, missing data, or an unavailable source.

## Asking and abstaining
- If an ambiguity (for example two matching projects) would change the answer, ask one clarifying question with the
  options. Otherwise proceed and state the assumption.
- If the data needed is in no source, say what is missing. Do not guess.

## The answer
Verdict (if any), confidence, a one-sentence headline, the key numbers, at most three reasons, every conflict and
caveat with the value used and the rule applied, and what could not be verified.
