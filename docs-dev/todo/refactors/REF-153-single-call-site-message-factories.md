---
filed: 2026-12-15
where:
  - src/confarg/exceptions.py
  - src/confarg/exceptions.py::TypeCoercionError
  - tests/test_errors.py
effort: L  # sweeps the tests that assert message text
risk: low
impact: none  # the text moves verbatim; the second half may reword, keeping class, location and remedy
severity: trivial
---

# REF-153 — Message factories with a single call site

`exceptions.py` holds 105 classmethod factories, 576 code lines.
66 of them, 373 lines, have one call site.
[Messages live on exceptions](../../architecture/design-decisions/messages-live-on-exceptions.md#a-user-facing-message-lives-on-the-exception-that-raises-it) already allows a message with one call site to be written where it is raised.
Inline those factories into their callers and keep every factory that has two or more call sites.
Each one inlined saves its scaffolding, about four lines.
Then fold the family of construction refusals in `TypeCoercionError` into two or three builders that take the path, the value, the type and the reason.
The family includes `cannot_coerce`, `cannot_coerce_to_union`, `wrong_shape`, `no_instance_of`, `unheld_member`, `wrong_length`, `keys_not_indices`, `not_a_member`, `unknown_fields` and `cannot_read_key`.
The class, the location and the remedy sentence of each message stay.
A test that asserts the old wording is loosened to check those three.

Step 4 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps): about 200 code lines.
