# A Literal member is what PEP 586 allows

PEP 586 allows a `Literal` member to be an `int`, `str`, `bytes`, `bool`, an `Enum` member or `None`, and nothing else; `typing` does not check it at runtime, so confarg does (maintainer's choice, BUG-255).
confarg reads the members a value can spell: an `int`, `str`, `bool`, `Enum` member or `None` (`_types._literal_values`).
The other two kinds are told apart, because they are two different mistakes:

- A `bytes` member is valid typing confarg cannot read, as it reads no `bytes` field.
  It is skipped, as an unsupported branch of a union is: PEP 586 reads `Literal[b"ab", "cd"]` as `Literal[b"ab"] | Literal["cd"]`.
- Any other member makes the annotation invalid, which every type checker reports.
  It is refused wherever a value reaches it ([a forbidden member makes the annotation invalid](#a-forbidden-member-makes-the-annotation-invalid)).

```python
@dataclass
class C:
    a: Literal[b"ab", "cd"] = "cd"
    b: Literal[b"ab"] = b"ab"
    c: Literal[1.0, 2.5] = 2.5  # rejected by ty, mypy and pyright
    d: Literal[1.0] | str = ""  # rejected by ty, mypy and pyright
```

| Value | Builds |
|---|---|
| `--a cd` | `'cd'` |
| `--a "b'ab'"`, file `a: !!binary YWI=` | `Cannot coerce … to Literal['cd'] at 'a'` |
| `dump(C(a=b"ab"))` | refused, naming the bytes member |
| `--b ab` | `Unsupported leaf type Literal[b'ab'] at 'b'` |
| `--c 1`, file `c: 1.0` | `Invalid annotation Literal[1.0, 2.5] at 'c': its member 1.0 is of type float; …` |
| no value for `c` | `2.5`: the refusal is lazy |
| `--d 1` | the same refusal; `str` does not take the value instead |
| `--d a` | the same refusal |

The refusal is lazy, as an unsupported leaf's is: a field no value reaches keeps its default, and `dump()` writes a value typed by it as the value it is, or a placeholder where no file holds it.
Registration offers the members confarg reads as the flag's choices, and none for a `Literal` construction refuses, so the framework hands the value to confarg rather than refusing it with members no value reads as.

## A forbidden member makes the annotation invalid

`_types._forbidden_literal_member` is the one answer: the first member PEP 586 forbids that a type reaches, through a union's branches and a collection's item types, never into a struct, whose fields are reached as fields.
It does not enter an alias it is already inside, where it would recurse without end: `type Json = int | list[Json]` reaches nothing below `list[Json]` it did not reach at `Json`.
`_coerce._refuse_a_forbidden_literal` raises it as a `TypeCoercionError`, asked by `_coerce_leaf` for a leaf, by `construct()` for a union before any branch is tried and before a `None` is taken, and by the serializer for a leaf and a union.

The union is refused, not walked, because a union skips a branch that refuses the value: an unsupported `bytes` branch is skipped so that `bytes | int` still reads an int ([an unsupported branch is skipped, and named](#an-unsupported-branch-is-skipped-and-named)).
Were the invalid `Literal` one more unsupported leaf, `d` above would build the text `'1'` without a word.
A valid annotation's unsupported branch has a use, a value set by code that builds the object; an invalid annotation has none, since no checked program holds one.

## An unsupported branch is skipped, and named

A branch of a union that construction reads no value as, such as `bytes`, `complex` or a class nobody registered, is skipped: `bytes | int` reads `--x 1` as `1`, its `bytes` branch left to code that builds the object.
A value no branch takes is refused naming the branches skipped so, each on its line as every variant's reason is ([a union refusal names each variant's reason](../types/construction.md#a-union-refusal-names-each-variants-reason)): `bytes: no leaf type confarg reads`.
Unnamed, the refusal would read as a wrong value, though no value can reach `bytes`.

## Rejected

- PEP 586's members exactly, a `bytes` member read.
  No channel spells one but YAML's `!!binary`, a token would match only the member's `str()` (`--a "b'ab'"`), and the JSON and TOML writers refuse the dumped value; a `bytes` field is no leaf either.
- Making `bytes` a leaf for the member's sake.
  It needs a spelling per channel and per writer, base64 or otherwise, which a `bytes` field would need first.
- Refusing eagerly, as msgspec does when it builds a decoder: every `load()`, `build()` and `populate_*` would walk the whole target type first, a walk confarg has nowhere else, and an untouched `bytes` field would still be refused lazily.
- Refusing a union with any unsupported branch.
  Stricter and simpler, but `bytes | int` would read no int, though the annotation is valid and the int branch takes the value.
- Skipping a forbidden `Literal` branch like a `bytes` one.
  One rule, but it changes `d`'s value without a word, the type checker's warning on the annotation being the user's only clue.

## Precedents

msgspec refuses every `Literal` member but `None`, a bool, an int and a str, `Enum` members and `bytes` included, when it builds a decoder, whether or not the data holds the field (run).
pydantic and cattrs accept any member and match it by equality, so `Literal[1.0]` takes `1` (run).
For a union with a branch they cannot read (`Foo | int`, `Foo` a class none of them knows), pydantic, msgspec and cattrs all refuse the whole type; none skips the branch (run).
