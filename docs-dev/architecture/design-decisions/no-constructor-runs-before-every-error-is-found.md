# No constructor runs before every error is found

`build()` constructs in two passes (`_typedload._phase.two_phase`, FEAT-5).
The dry pass walks the whole configuration as construction does, reading every leaf, import, Enum member and builtin's subclass, and calls no constructor: where one would build an object, it holds a stand-in, `_phase.Unbuilt`, carrying only the object's class.
A `default_factory` is user code too: where construction fills a member from one, the dry pass holds the stand-in, and the real pass calls the factory; the default layer calls each factory once before the dry pass, to lay what it makes, so its side effects run on a configuration then refused ([a made default is made once](a-field-default-is-the-base-layer.md#a-made-default-is-made-once)).
It collects every error it meets rather than stopping at the first.
Only once it found none does the real pass walk again and call the constructors.

| `build(App, …)` | in one pass | in two passes |
|---|---|---|
| `db.port: "x"`, `train.epochs: "y"` | `db.port` refused, after `Db` was not built | one `ConfargErrorGroup` listing both, nothing built |
| `db: {host: h}` with `Db.__init__` opening a connection, `train.epochs: "y"` | the connection opened, then `train.epochs` refused | `db.port` missing and `train.epochs` refused, no connection opened |
| a valid configuration | built | built, each constructor called once |

`confarg.check(target, data)` is the dry pass alone: the same input as `build()`, its expressions resolved, every error raised as `build()` raises it, and nothing built.
It is one-directional: what it refuses `build()` refuses, and what it accepts may fail in a constructor, a `__post_init__` or a `call:`, which it never runs.

The walk itself, `_construct.construct`, runs in one pass (`_phase.Phase.ONE_PASS`) where confarg calls it outside both: a dump reading a value back (`_serialize._read_quietly`) and a typed leaf read before resolution (`_typed_read._read_built`) ask only whether a value reads, and take any refusal as a no.

Rejected:

- Reporting every error, constructors running as they go (pydantic, cattrs' `detailed_validation`): a validator or an `__init__` would run, with its side effects, on a configuration that is then refused for an error elsewhere.
- Stopping at the first error, but calling no constructor before it: the user would fix one error per run.
- A separate validator walking the types: a second reader of every type kind, which would drift from construction's; the dry pass is construction's own code, switched by a `ContextVar`.

Precedent (from their documentation): jsonargparse validates the whole parsed configuration before `instantiate_classes()` calls any class, and reports its first error; pydantic and cattrs collect every error, their validators running as they go; msgspec and dacite stop at the first.

## Several errors raise together

One error raises as itself; several raise as one `ConfargErrorGroup`, an `ExceptionGroup` and a `ConfargError`, so `except ConfargError` catches it and `except*` splits it by type.
Its message counts them and names the target (`3 errors building App`), and `str()` lists each one's message below it, one a line, as each reads when shown: a `MissingFieldError` in it names its flag under the CLI prefix, set by `load()` after the group was raised.
The errors are listed in walk order, a struct's fields in declaration order, and a group's carry no traceback of their own: Python prints each one's below the group, and where confarg met them says nothing a user can act on.
A lone error keeps its traceback, down to where it was raised.

What is collected: every field of a struct (an unknown key included), item of a list or set, key and value of a dict, position of a tuple and field of a namedtuple (`_phase.each`).
A parent whose child failed raises `_phase.Collected`, so nothing is built from a part known to be wrong.
What is not collected:

- A union variant on trial stops at its first error (`_phase.failing_fast`): the walk reads that error to pick the next variant, and its refusal lists each variant's reason ([a union refusal names each variant's reason](../types/construction.md#a-union-refusal-names-each-variants-reason)).
  A variant selected by its tag or by its keys is no trial, and collects.
- Resolution stops at its first error: an expression that does not resolve leaves no value to check below it.
- A bound (depth, copies) ends the walk: past it, the data cannot be trusted to be walked.

A site that adds to an error on its way up (a remedy naming the root's `json` cast, the none-word remedy of an Optional) wraps the construction below it in `_phase.decorating`: an error the dry pass collects never passes the site's `except`.

Rejected: always a group, which breaks every `except MissingFieldError` for the one-error case; a list in one `ConfargError`'s message, which `except*` cannot split.

## A constructor's TypeError is a refusal

What user code raises in the real pass, a constructor, a `__post_init__` or a `call:` target, leaves `build()` by one rule (`_phase.user_code_failed`, BUG-269):

- a `TypeError` refuses the arguments confarg passed: it is a `TypeCoercionError` naming the class or the call and the path, chained to it (`_Base at 'b' refused its arguments: Can't instantiate abstract class …`);
- anything else is the user's own validation, which a caller may be catching by its type: it is raised as it is, with a note, `while building _Checked at 'c'` or `while calling 'pkg.make' at 'n'`.

It crosses every walk unchanged, carried by `_phase.ConstructorFailed`: the dry pass alone picks a union's variant, so a constructor's exception never moves the walk to the next one.
`list[Small] | list[Big]` given `[{n: 3}, {n: 30}]`, where `Small` refuses 30, raises `Small`'s refusal, where moving on would build `[Big(3), Big(30)]`.

Rejected: wrapping everything (cattrs' `ClassValidationError`), which hides a `ValueError` a caller catches; wrapping nothing (dacite), which leaves the path out of an abstract class's refusal.
Precedent (from their documentation): pydantic wraps a validator's `ValueError` and `AssertionError` into its `ValidationError` and lets other exceptions through; jsonargparse lets a class's exception out of `instantiate_classes()` as it is.

## What the dry pass cannot see

- A `call:`'s value is unknown until the call is made (`_phase.unknown`): construction below it, and the arguments of a target it computes (`{bind: {call: pkg.make}, args: …}`), are checked in the real pass.
- A builtin's subclass holding an object is called in the real pass only, since the dry pass holds stand-ins where its items would be: what its constructor checks of them is a constructor's refusal (`_construct._as_subclass`).
- A method read off an owner it builds, by `classfn:` or by a `bind:` naming an instance method, is read off the owner's class (`_phase.method_of`), never off the stand-in, whose own `__call__` is no method of the class; its arguments are checked against it.
  The owner a `bind:` builds with no argument is checked by its signature, and built in the real pass.
- The Protocol check of a built object reads its data members off the instance, which the dry pass does not build.
- A missing field built from nothing is a guess the empty call confirms ([a missing field built from nothing](../types/construction.md#a-missing-field-built-from-nothing)): a class whose empty call refuses is reported missing in the real pass.

## How each step runs once

A leaf the dry pass read is not read again: `_phase.read_once` keeps each by its path, its type and its data, and the real pass takes it, so a registered coercer runs once and a float overflow warns once.
A constructor runs once, in the real pass.
A constructor's own code runs outside both passes (`_phase.user_code`), so a `build()` it makes runs its own.

User code that reads a value is the exception to the title: a registered coercer, and a builtin's subclass holding no object (`class Tags(list[int])`), run in the dry pass, before every error is found.
They read a leaf, or validate plain values as a coercer does, and their refusal is an error the dry pass collects beside the others, which a call deferred to the real pass would hide until every other error is fixed.
Each runs once: the real pass takes the value the dry pass kept (`read_once`), the subclass's by the plain value it was given.
A `build()` either makes runs its own two passes, since `two_phase` sets every `ContextVar` afresh.

Construction costs about 1.6 times a single pass on a 60-struct configuration, about 8 ms, and `build()`, which resolution dominates, the same within noise.
