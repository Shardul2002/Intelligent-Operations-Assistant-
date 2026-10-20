# ADR 0001: Domain validation substituted with a self-assessment, not real interviews

## Context
`requirements.md` 1.2 frames the real problem as "an assumption to validate in P0,"
and `DEL-7` calls for "short interview notes from the P0 domain validation (what
changed because of them)." This is a solo portfolio project with no access to real
operations leaders, planners or procurement staff to interview during P0.

## Decision
Skip live interviews. Substitute a short self-assessment, written here, checking the
premise against widely documented industry patterns rather than first-hand testimony.
Scenario-card count is also capped at 2 (one QF1, one QF2) instead of the "10
scenario cards runnable" P0 exit criterion, to avoid over-investing in one data type
before the rest of the system exists - see project.md D13/D14.

## Self-assessment: is the core premise realistic?

**Claim being checked** (`project.md` section 1): project-based manufacturers lose
time because material-readiness answers are scattered across an ERP, a planner's
Excel tracker, stores sheets, supplier emails and chats, and these disagree.

This matches patterns that are well documented in supply-chain and ERP-implementation
practice, independent of this specific (fictional) company:

- **Shadow Excel trackers alongside a live ERP** are a textbook symptom of
  under-adopted or poorly configured MRP/APS systems in make-to-order and
  engineer-to-order manufacturing - planners keep their own tracker because the ERP's
  numbers lag or don't capture exceptions. This is the direct real-world analogue of
  CH2/CH3 (conflicting values, staleness).
- **Available-to-promise (ATP) checking** is itself a mature, named ERP capability
  (SAP ATP, Oracle ATP/CTP, etc.) precisely because "do we have enough material by
  date X" is not a trivial single-table lookup - it requires netting on-hand stock,
  holds, reservations and inbound supply, which is exactly QF1's reasoning chain
  (`requirements.md` section 4). That a dedicated ERP module exists for this is
  evidence the underlying question is genuinely hard, not invented for this project.
- **Reservation contention between projects** (CH13) is a known failure mode in
  engineer-to-order environments that lack finite-capacity, project-aware allocation -
  informal or first-come stock claims across concurrent projects is a common real
  complaint, not a contrived test case.
- **Unreliable promised dates vs. informal supplier commitments** (CH7) matches a
  widely reported procurement complaint: ERP promised dates are often stale or
  optimistic compared to what a supplier actually said in a call or email thread.
- **Unit-of-measure mismatches** (CH6: kg vs MT, pcs vs box-of-N) are a long-standing,
  well-known data-quality problem in manufacturing master data, especially across
  systems maintained by different teams (stores vs. planning vs. procurement).
- **Contract amendments superseding earlier terms** (CH8) is standard in EPC/ETO
  contracting with liquidated-damages clauses, where tracking the *current* governing
  version matters and is easy to get wrong manually.

**Conclusion:** the premise is grounded in recognizable, independently documented
industry patterns, not a toy problem invented to fit a demo. The specific numbers,
company name and challenge catalog in `project.md`/`requirements.md` are still
fictional and should be labeled as such in any portfolio write-up.

## Caveat (explicitly, not glossed over)
This is a plausibility check from general domain knowledge, not evidence from real
practitioners. It cannot validate: the *relative frequency* of each challenge at a
real company, whether leaders actually phrase questions the way the query families
assume, or whether the proposed Answer Card format matches what a director would
actually find useful. `DEL-4` ("design decisions and what did not work") should state
plainly that domain validation was self-assessed, not interview-based, so anyone
reading the portfolio report understands the limitation.

## Revisit when
Real practitioner feedback becomes available (even one informal conversation), or
before claiming in any public write-up that the problem was "validated" rather than
"judged plausible."
