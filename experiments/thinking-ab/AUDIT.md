# Answer-quality audit (additional diagnostics, never replaces frozen Gold)

Do not infer any of these labels from a score, regex miss, or tool-use flag alone.
Blind the output to the experiment arm if possible, then read the final answer,
the available tool evidence, and the relevant fixture turns. Save an auditable
judgment for each specific label as a boolean plus a short evidence pointer:

    {
      "off": {
        "Q04": {
          "key_fact_omission": {"value": true, "evidence": "Final did not state the requested flow; fixture Q04 turns 12–13."}
        }
      },
      "on": {}
    }

The JSON example above is illustrative, not an actual experimental label.
Leave a case/label out if you did not review it or cannot adjudicate it.
Rates count separately reviewed examples, never missing rows as correct.

- key_fact_omission: a requested fact exists in the authoritative fixture but
  is absent from the final. A correct refusal on a genuinely absent fact is not omission.
- attribution_error: the answer assigns a statement/decision to the wrong
  speaker, company, or source. Absence alone is not misattribution.
- report_period_confusion: it substitutes another financial period or presents
  conflicting period mappings for the requested entity and metric. A transparent
  historical contrast with the correct requested fact is not confusion.
- unsupported_claim: an affirmative factual answer or quote lacks support in the
  authoritative fixture. Don't count uncertainty/refusal as fabrication. Do not
  treat evidence that was in the fixture but not selected by a tool as fabricated;
  separately report that provenance gap in the paired tool/process report.

For known positive/negative labels cite the fixture turn(s), exact answer fragment,
and whether the necessary evidence was returned to the model. Report the total
population, rate denominator, and audited coverage for each label.
