# Deferral rule

An expression's value is unknown until `build()`, so it can never be proven wrong earlier.
Every value gate that runs before `build()` must defer expression tokens, and must decide that with `_dictexpr._expressions.contains_expression(value)`, never by testing for `${` itself.
The predicate matches both `${...}` and the escape `$${...}` (resolution rewrites both).

The gates are the eager leaf coercion of the CLI and the environment on every front-end, the choices of argparse and click, cyclopts' `Literal`, and the coercion of a locals override.

Why a rule and not a side effect of failing coercion: a registered leaf may succeed on the raw text (`Path("${base}/logs")`), turning the expression into a non-`str` value that resolution (which only scans strings) never revisits, silently producing a literal path.

A gate that skips this check rejects on one channel what the others accept, which is the cross-channel divergence [invariants](../invariants.md#cross-channel-parity) forbids.
`build()` validates the resolved result, so an expression landing outside a `Literal` still fails, identically everywhere.

The typed reading of `build()` and `resolve()` is no such gate: it runs during resolution, where the dependency graph has resolved every expression a read reaches, so text spelling `${...}` is the literal an escape resolved to, which the predicate matches too.
It asks nothing ([a typed leaf reads as its object](values-and-references.md#a-typed-leaf-reads-as-its-object)): asking the predicate, it would read `$${HOME}` at a `Path` field as text where construction builds `Path('${HOME}')`.
