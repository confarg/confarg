# Quoted code keeps the formatter's spacing

Between a Markdown block and the prose around it, one blank line.
Inside a fenced `python` block, whatever `ruff format` gives that code: two blank lines around a top-level `def` or `class`, one between statements.
A blank-line sweep of the docs collapses the runs outside code blocks and leaves the interiors alone, which matters most for a hand-copied block ([some quoted blocks stay hand-copied](quoted-blocks-stay-hand-copied.md#some-quoted-blocks-stay-hand-copied)).

Why: the docs quote real, formatter-clean files — the `markdown-code-snippet` hook regenerates the annotated blocks from them, and mkdocstrings renders the code it quotes verbatim (observed: a double blank line inside a docstring's code block survives the build).
Collapsing an interior run makes the block disagree with the code it quotes, and a reader who copies the snippet into a file gets a reformat diff: given the same code with one blank line after a top-level `def`, `ruff format` re-expands it to two.
Precedents: PEP 8 and every Python formatter require the two blank lines.
Cost: a docs sweep must know which side of the fence it is on, and nothing mechanical flags a wrongly collapsed interior.
