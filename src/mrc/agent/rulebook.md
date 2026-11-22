# Company rulebook (version r-v8)

Policy for judging material readiness; not data description (see the data guides), not procedure.

## Definitions
- **Usable now** = on-hand - quality hold - active reservations held for *other* projects. A project's own
  reservations stay available to it.
- **Inbound** = the *unreceived remainder* (ordered - received) of open purchase-order lines promised on or before
  the date that matters. A line with no promised date does not count.
- **Requirement** = the BOM quantity, needed by the milestone date its line is tied to.
- **Available by a date** = usable now + inbound by that date.
- **Days of cover** states its basis. Without consumption history you may spread the requirement evenly to the
  milestone, but call it an assumed rate, never actual consumption. Give a low-high range when inputs differ.
- **At risk in a window:** the project's dispatch milestone is inside the window and a BOM line is uncovered by that date. A project
  with no BOM cannot be assessed.
- **Days to impact** = days from the as-of date to that milestone. **Penalty exposure** = the contract penalty if dispatch slips
  until the last uncovered line is covered (full weeks, up to the cap).

## Which source to trust
Where sources report the same fact, prefer them in this order (first is most trusted):
- **Stock on hand:** a recent physical count, then the system-of-record stock figure, then a planner's own tracker.
- **Quality hold:** the latest quality notice or note overrides any stock figure.
- **Inbound date:** the latest firm supplier statement, then a revised date in the order record, then the original
  promised date, then a tracker. A hedged statement ("should arrive") is probable, not firm.
- **Inbound quantity:** a goods-receipt record, then a supplier statement, then the order line.
- **Contract terms:** the latest amendment in force on the as-of date, then the original. Never present a superseded
  value as current.
- **Project, BOM and milestone dates:** the system of record.
A source that is unavailable is skipped: use the next in the order and name the gap.

## Reading messages and documents
- A message is firm only if it commits without hedging ("should", "tentatively") or a condition. A hedged one is probable; an
  offer that depends on an approval or a fee is no promise until then.
- Quoted earlier text is history, not a new statement. A later message that corrects or cancels an earlier one replaces it: read
  a thread to its end.
- A request nobody confirmed, or a conversation that stops without a decision, is not a reservation, an approval or an agreement.
- An agreement or amendment (the latest in force) binds over what a representative writes; give its figure and say when a message
  differs.
- Offer a substitute only if its specification approves it, and state any condition. A hold notice and its latest release say what
  is held now.
- An expedite fee needs approval, in writing before the supplier's deadline, by the role the procedure names for its amount; until
  then it is not approved, and approval by a lower role is not valid.
- A blank means no data, not zero. Mixed scales (0.92 and 95%) are brought to one, and that is stated.

## Checking sources
Before relying on one source for a fact, check every other source that holds the same fact. A disagreement
is a finding to report.

## When a source is stale
A system record not updated within 7 days of the as-of date, or a physical count older than 30 days, is stale.
- If a fresher source covers the same fact, use it; mention the stale one only if it disagrees.
- If nothing fresher exists, use the stale value, state its date, and rate confidence no higher than MEDIUM.

## When sources still disagree
If the order and freshness cannot settle it, keep both values as a range, decide on the cautious end (lower
availability, later arrival, higher quality hold), and state both. Records that look like repeats (same order, item
and date) are counted once and flagged. A quantity with no unit takes the unit of the matching system-of-record
entry; state that assumption.

## Numbers
- Every total, conversion, date difference and penalty comes from a calculation tool, never mental arithmetic. Units
  are converted only by the calculator; an unknown unit stops the calculation.
- Every figure in an answer must trace to a source record or a calculation.

## Verdicts and confidence
- **YES**: met on the cautious reading. **NO**: not met even on the favourable reading. **AT RISK**: met only on the
  favourable reading. **CANNOT DETERMINE**: needed evidence is missing. A quantity question (such as a penalty) has no
  verdict; the answer is the number.
- **HIGH**: every key fact is fresh and the sources agree. **MEDIUM**: a disagreement settled by the rules above, or
  one stale source. **LOW**: a disagreement left open, missing data, or an unavailable source.

## Asking and abstaining
- Before asking, check whether the question's scope settles it (e.g. only one candidate is used by those
  projects). Ask one clarifying question with the options only if an ambiguity that would change the answer remains;
  otherwise proceed and state the assumption.
- If the data needed is in no source, say what is missing. Do not guess.

## Actions
- When a project is short or at risk, look for ways to close the gap before answering: expedite an open order, use an approved
  substitute, or reorder from an approved supplier.
- An action is feasible only if the time to act has not passed, the supply arrives by the needed date, the minimum order and any
  condition are met, the supplier or substitute is approved (a lapsed approval is not), and the required approval can still be
  obtained. Never show an infeasible action; if none is feasible, say so and name who should decide.
- Rank feasible actions by whole gap closed, then cost, time, and fewest conditions. Always state the cost of doing nothing.

## The answer
Verdict (if any), confidence, a one-sentence headline, at most six key numbers, at most three reasons, every disagreement
and caveat with the value used and rule applied, and what could not be verified. Key numbers are the figures the verdict
rests on: for a readiness question, required against available for the items that decide it; otherwise the amount, date
or total asked for.
