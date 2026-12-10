# Some quoted blocks stay hand-copied

Under `examples/`, a fenced `python` or `yaml` block is generated from a real file wherever one exists — the `markdown-code-snippet` hook rewrites the block from it, so the two cannot drift ([quoted code keeps the formatter's spacing](quoted-code-keeps-formatter-spacing.md#quoted-code-keeps-the-formatters-spacing)).
Three kinds of block stay hand-copied on purpose, each because no honest source exists to quote:

- A bare expression no script holds.
  The `merge()`/`dump_file()`/`build()` trio in `24_local_variables`: no script of that folder runs it, and a script written only to be quoted is dead example code.
- A staged teaching variant.
  `4_leaf_types` first registers `Int` without a `serialize` argument and introduces the serializer a page later, while the shipped `custom_leaf_type.py` registers with both.
  The block teaches the progression, and quoting the script would spoil it.
- A file the run itself writes.
  `23_variable_scopes` shows the `saved_config_*.yaml` files a `dump_file()` produces.
  They are `gitignore`d, so annotating them fails the hook on a clean checkout.

The hook quotes a `type` statement and a `# [snippet: name]` … `# [/snippet]` region of any file, so a `type Config = …` block and a bare expression a script runs are generated (REF-124).

Why: a source file written only to be quoted rots invisibly the same way, in a file the reader can also open, and the docs' spacing rule ([quoted code keeps the formatter's spacing](quoted-code-keeps-formatter-spacing.md#quoted-code-keeps-the-formatters-spacing)) only holds because quoted code is real.
Precedents: Sphinx's `literalinclude` reaches a file at the same granularity — whole file or marker-delimited span — and its ecosystem accepts hand-copied snippets where no marker exists.
Cost: a sweep must know which blocks are generated and which are authored, and a hand-copied block can silently disagree with the code it describes.
