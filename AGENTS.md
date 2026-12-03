# Working in Clinical Agent Simulator

Read README.md and docs/DESIGN.md first. This project is currently in design:
discuss unresolved method choices before substantial simulator implementation.

- This repository is independent of SEAL-ID. Do not modify the source project.
- datasets/ contains local copied inputs. Preserve their original bytes and
  manifests; place derived scenarios in separate versioned outputs.
- Do not broadly scan or print clinical records for routine code work. Use
  synthetic fixtures and explicit dataset loaders. Never commit datasets, private
  references, credentials, model weights, or episode outputs by default.
- Keep underlying scenario state, published chart state, and each agent's
  observations distinct. Private diagnoses, construction labels and scoring
  references never enter candidate requests or candidate-accessible tool data.
- Keep training and evaluation membership separate. Sibling scenario variants
  remain in one split. NEJM is development evaluation, not training data.
- KB statements are general knowledge, not patient-specific evidence. A generating
  diagnosis does not establish what is diagnosable from the visible case.
- Unknown findings remain unknown. Any added chronology, future results or
  treatment response is an explicitly authored scenario assumption.
- The simulator owns clinical time and state transitions. Model runtime is a
  separate quantity. Record actions, delivered information, resource versions and
  actor attribution so episodes can be replayed and audited.
- Infrastructure failures remain unscored failures, never clinical outcomes.
- Local structural checks do not establish clinical validity or remote execution.
- Check Git status before edits and preserve unrelated work. Use focused,
  meaningful verification appropriate to the change.
