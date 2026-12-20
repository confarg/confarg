---
filed: 2026-12-15
where:
  - src/confarg/_json.py::loads
  - src/confarg/_files.py::_refuse_yaml_key_written_twice
  - src/confarg/exceptions.py::InvalidConfigFileError
effort: S
risk: low
impact: none
severity: trivial
---

# REF-154 — Three formats, three refusals of a key written twice

JSON, YAML and TOML each refuse a key written twice in a document, by [a document writes each key once](../../architecture/pipeline/deep-merge.md#a-document-writes-each-key-once).
Each format detects the duplicate in its own code and builds the refusal in its own code too.
YAML has to keep its walk over nodes, because of anchors and merge keys.
What the three can share is the refusal and the bookkeeping that detects the duplicate.

Step 5 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps): about 15 code lines.
