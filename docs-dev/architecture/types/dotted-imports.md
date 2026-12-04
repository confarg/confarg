# Dotted imports

`_import_dotted` imports the module prefixes of a dotted path shortest first and keeps the longest that is a module, then `getattr` for the rest, then falls back to `builtins` so `int`, `str`, … need no prefix (this is what makes `--value int` work for `str | type`).
An undotted name goes to `builtins` alone, never to an import ([below](#a-bare-word-is-never-imported)), so a builtin name and a module of the same name never meet.

`dotted_name` is the inverse and the **one writer**: every dotted path confarg emits — a union class tag, a `type[X]` leaf, a callable spec, the class names listed in an error — comes from it.
An object defined in a class keeps the rest of its `__qualname__` after its outermost holder, because that is what `_import_dotted` resolves back: a class nested inside a class is reached as `Outer.Inner`, and a tag naming it `Inner` is unloadable.
The holder is named as the module that publishes it holds it, which may not be `__module__` or its `__qualname__` ([below](#a-path-names-the-module-that-publishes-the-object)).
The reason the function exists rather than the f-string being repeated is that the divergence is silent and asymmetric — the writer picked `__name__`, the reader `__qualname__`, and `dump()` emitted a tag its own `from_dict()` could not read (BUG-41, closed).
A class nested in a *function* has no path under either spelling: its qualified name holds `<locals>`, and a tag naming it is imported like any other, so it is refused at `dump()` ([below](#a-dotted-path-is-written-only-when-it-imports-back)).
Writer and reader now sit in the same module, side by side.

A bound method is the one object whose qualified name is not its path: `Sub().m` has the `__qualname__` `Base.m` when the base defines `m`.
`dotted_name` therefore spells a bound method as its owner's path plus `__name__`, the owner being the class it is bound to (the instance's class, or the class itself for a class method), as `pickle` reduces a bound method to its `__self__` and `__name__`.

## A C type's method is named through its class

A method of a C type has no `__module__`: `str.upper`, `dict.get` and `datetime.datetime.isoformat` are method descriptors, `int.__add__` and `object.__init__` slot wrappers, `dict.fromkeys` and `datetime.datetime.now` builtin class methods.
A Callable field takes each from its path and keeps it as it is ([auto-binding](../callables.md#auto-binding)), so `dump()` has to write that path back.
`dotted_name` names it as it names a bound method, its owner's path plus `__name__`, the owner being the class Python records: a descriptor's `__objclass__`, a builtin class method's `__self__` (`_import._c_owner`).
So `str.upper` dumps as `builtins.str.upper`, as `len` dumps as `builtins.len`, and the path is checked like any other before it is written ([below](#a-dotted-path-is-written-only-when-it-imports-back)).
Until BUG-195 `_serialize_callable` wrote a path only for a callable with a `__module__`, and refused every one of these as a callable "with no dotted path" it had itself built.

Two C callables have no class to be named through.
A C static method (`str.maketrans`, `bytes.maketrans`) has `None` for `__self__`, and before 3.15 no `__module__` either; 3.15 gives it `builtins`, and it dumps from there.
A C method bound to an instance (`"abc".upper`) is bound to a value no spec builds, since `classfn:` opens no C method ([classfn names an instance method](../design-decisions/classfn-names-an-instance-method.md)).
Both are refused at `dump()` ([limitations](../limitations.md#callables-and-serialization)).

Rejected: reading the owner off `__reduce__`, which is how `pickle` writes all of them, a C static method included (`str.maketrans.__reduce__()` is `(getattr, (str, 'maketrans'))`).
It would close the gap three `maketrans` methods leave before 3.15 by leaning on the pickle protocol rather than on the attributes `inspect` documents; 3.15 closes it on its own.
jsonargparse's `get_import_path` refuses every C type's method.

A failure raised *inside* an importable module is kept distinct from "this prefix is not a module": only a `ModuleNotFoundError` whose `name` is the prefix itself means the prefix is simply not importable, and the walk stops there; its ancestors all imported before it, so none of them can be the module not found.
Any other failure raised while loading the module — a broken transitive dependency, a failed `from x import y`, a circular import — comes from a module that does exist and is surfaced as `SymbolImportError` rather than swallowed and masked as a typo'd path.
The discriminator is `ModuleNotFoundError.name`, because `ImportError` is the shared base of "module not found" and "module found but its imports failed".

## A path names nothing, or a module fails

The two failures are two exceptions.
`SymbolNotFoundError`, a subclass of `SymbolImportError`, says nothing answers to the path: no module prefix imports, the attribute chain breaks, or the string is no dotted path of identifiers at all.
A plain `SymbolImportError` says a module on the path exists and failed while it was imported.
Every `except SymbolImportError` still catches both, as `except ImportError` catches the `ModuleNotFoundError` the subclass is modelled on.

A union needs the difference (BUG-230).
A reference variant that finds nothing has refused the value, and the next variant reads it: `"hello"` in `type | str` is the text.
A module that fails stops the union instead, as it stops a lone field: the path names real code that is broken, and holding it as text would hide the failure until the string is used as a class.
The reader of a class path (`_callable._import_class_by_path`, [below](#a-tag-is-a-dotted-path)) turns the first into the `TypeCoercionError` the union's variant loop skips, and re-raises the second with the field's path, which the loop does not catch.

The module that fails is the one the message names.
The prefixes are imported shortest first, so the first import that raises is that module's own: `pkg.sub.Thing` with a broken `pkg/__init__.py` reports `error loading module 'pkg'`, and a broken `pkg/sub.py` `error loading module 'pkg.sub'`.
Every ancestor of a module is a module, so the walk can stop at the first prefix that is not one; it imports what the longest-first walk imported, and resolves every path as it did.
That walk named the prefix it was trying, `brokenmod.Thing`, since `import_module("brokenmod.Thing")` runs `brokenmod` on the way (BUG-256).
A failure inside a module the path's module imports names the path's module, as a missing dependency always did: the user wrote that one, and the module that raised is in the chained cause and the traceback.
`pkgutil.resolve_name`, `pydoc.locate` and Hydra's `_locate` walk shortest first too; `pydoc` names the path's module the same way (`problem in brokenapp`).
Rejected: keeping the longest-first walk and importing the ancestors again on a failure to find the culprit, which runs a failed module's top level twice, since a failed import leaves nothing in `sys.modules`.

A `RecursionError` or a `MemoryError` raised during the import passes through as it is.
Nothing tells whether the module's own code raised it or the caller's stack ran out a few frames below the limit, and wrapping it named a sound module as broken (`error loading module 'freshmod.Thing': maximum recursion depth exceeded`), the relabelling [catching `RecursionError` at the public functions](../design-decisions/a-configuration-nests-at-most-64-levels.md#rejected) was rejected for.
A module that recurses at its top level loses its name from the message; its frames stay in the traceback.
Every reader that catches `SymbolImportError` lets it through the same way, the dump's reads-back check (`imports_back`) and the auto-binding test (`_callable._instance_method_owner`) included, where it used to read as a path that does not import back.
So does every reader that answers "names nothing" for a path whose import fails, whatever it raised, through `_import.ignoring_failures`: the tag scans before registration, the `--config` files they read, and what an opener names in `_naming` (a `classfn:` spec's owner, a target's arguments).
Swallowed there, it hid an unbounded recursion of registration as a path naming no class (BUG-358).
`pkgutil.resolve_name` and jsonargparse's `import_object` let it out raw; `pydoc.locate` wraps it.

The syntactic check comes first because `importlib.import_module` refuses an empty or a relative name with a `ValueError` or a `TypeError`, which the broken-module branch used to report as `error loading module ''`: under that reading, `type | str` would have refused the empty string.
A string with a space, a slash or an empty part never reaches the import machinery.

## A bare word is never imported

An undotted name is looked up in `builtins` and nothing else.
What an import of it could yield is a module, which is no class and no callable, so every reader refuses it; the import could only run the module's top level.
Before BUG-230 it did, for every word a union with a reference variant tried: `"this"` printed the Zen of Python, `"antigravity"` opened a browser.
Ranking a file's strings too would have extended that to every file value in a `type | str` field.
A dotted string still imports the module its path names, which is what recognizing a reference by import costs ([limitations](../limitations.md#callables-and-serialization)); pydantic's `ImportString` and Hydra's `_target_` import the same way.

## A dotted path is written only when it imports back

`dotted_name` spells a path; it does not promise one leads back.
A class or a function defined in a function has `<locals>` in its qualified name, a lambda `<lambda>`, and a module may hold another object under the name.
So a dump imports the path it is about to write, through `imports_back`, and refuses at `dump()` what would otherwise fail only on read-back (BUG-193): a class tag, a `type[X]` leaf or a `type[X]` key through `_serialize._class_path`, and a callable in `_serialize_callable`, which models auto-binding on top ([callables](../callables.md#a-path-is-written-only-when-it-reads-back)).
The refusal names where the class was to be written, `at 't'` or `as a key of the dict at 'kind'`, as every other refusal of `dump()` names its position; until FEAT-73 it named the class alone.
The comparison is `is`, or `==` for a class method, which is a new bound method on each access.
Precedent: `pickle`'s `save_global` looks the qualified name up in its module and refuses an object it does not find there as itself ("not the same object as").

## A path names the module that publishes the object

`__module__` says where an object is defined, which is not where it is published: on Windows `os.getcwd` is defined in `nt` and `os.path.join` in `ntpath` (`posix` and `posixpath` elsewhere), `asyncio.SelectorEventLoop` in `asyncio.windows_events`, `getpass.getpass` is `getpass.win_getpass`, `pathlib.Path` was defined in `pathlib._local` on 3.13 alone, and `functools.reduce` is defined in the accelerator `_functools`.
A path through the defining module loads on no other platform or version, or loads as another function: `ntpath.join` imports on Linux, and joins with backslashes (BUG-279).
So `dotted_name` names an object through the first module that publishes it and imports back (`_import._public_path`): CPython's public face of the defining module, then that module's ancestors shortest first, then the module itself; the defining path stands when none does.

- **A public face** is a module no attribute of the defining module names: `nt` and `posix` are published by `os` and `os.path`, `ntpath`, `posixpath` and `genericpath` (`getsize`, `commonprefix`, and on POSIX `exists`) by `os.path`, `_thread` by `threading`, the types `builtins` does not hold (`function`, `NoneType`, `module`) by `types`, and a stdlib accelerator `_x` by `x`, as PEP 399 lays them out.
  It is imported if it is not yet: a stdlib module named by convention, never by data.
- **A module publishes** what `from module import *` takes: its `__all__`, or every name not starting with `_` when it declares none.
  `__all__` is read as the object's own name is (below), so a lazy hook that raises for it declares none, and the module's public names stand in (BUG-282).
  `json.decoder.JSONDecodeError` is written `json.JSONDecodeError`, and a user's `myapp.models.Dog` is `myapp.Dog` once `myapp` imports it; `importlib.metadata.Pair`, which `importlib.metadata` holds without listing it in its `__all__`, stays where it is defined.
- **The name** is the object's own when the module publishes it, read with `getattr`, so a lazy module `__getattr__` (PEP 562) runs for that name alone, as reading the path back runs it.
  Otherwise it is the first published name the module's namespace holds the object under, so `getpass.win_getpass` is written `getpass.getpass` and `nt._path_normpath` `os.path.normpath`.
  The namespace runs no hook: a `getattr` on every name `concurrent.futures` publishes imports `multiprocessing` to spell a thread pool.
  A hook that raises holds nothing under the name, so the next module is tried, and an error message naming a class is not replaced by the hook's error; a `RecursionError` or a `MemoryError` passes through, as it does out of an import ([above](#a-path-names-nothing-or-a-module-fails)).
- **An object defined in a class** goes with its outermost holder: `myapp.models.Dog.make` is `myapp.Dog.make`, as a bound method is spelled through its owner's path.

Shortest first, because a defining module publishes its own objects too: `asyncio.windows_events.__all__` lists `SelectorEventLoop`, and `pathlib._local.__all__` listed `Path`.
Every candidate is checked with `imports_back` before it is written, so the spelling changes and never the object it names.
Reading is unchanged: a path through the defining module still loads wherever it did.

The path is no longer a function of `__module__` and `__qualname__` alone: it reads what the modules publish when it is written, so a package that stops re-exporting `Dog` makes the next dump write `myapp.models.Dog` where it wrote `myapp.Dog`, both of which load.
Writing it may import a public face and run a lazy hook for the object's own name, which every caller of `dotted_name` inherits, the messages that list classes and the CLI's completers included.
A class whose `__qualname__` was rewritten to another class's used to be refused, its path importing that class; it is now written by the name its module publishes it under, which imports back as it, as `getpass.win_getpass` is written by the name `getpass` publishes it under.
A class its module publishes under no name, one held under a name starting with `_`, is still refused.

The spelling a value was read from is not recorded, so where one object has two names the value cannot tell which was meant.
On Windows `ntpath.join is os.path.join`, so a `ntpath.join` meant to build Windows paths everywhere is written `os.path.join`, and reads as the POSIX join elsewhere ([limitations](../limitations.md#callables-and-serialization)).

Rejected:

- **Record the spelling an object was read from**, as jsonargparse's `ResolvedImportPaths` does for an instance.
  An object the program built has none, and a module function every configuration shares would take the spelling of whichever configuration read it last, which is why the object dump dropped its stamp ([the object dump writes state](../design-decisions/the-object-dump-writes-state.md#the-object-dump-writes-state)).
- **Search every loaded module** for one publishing the object, which needs no table but writes what the process happened to import.
- **A table of every divergent spelling**, which misses a third-party package laid out per platform and grows with each release.
- **Shorten only a defining module that is private or a platform's**, which keeps `asyncio.windows_events`, neither.

Precedent: `pickle` and jsonargparse write `ntpath.join` and `nt.getcwd`; jsonargparse shortens a path to the shortest module holding the object under its name (`json.JSONDecodeError`), without reading `__all__`.

## A tag is a dotted path

One function reads a class tag, `_callable._import_class_by_path`, for the four places one is written, all under the class key: a union's, a struct field's, and a `class:` spec on an `Any` node or a Callable field.
It reads a `type` / `type[X]` field's text too, which `_coerce_type_ref` hands it before checking the class against the bound (REF-101).
The tag is text, the spelling every channel shares; any other value, a number, a list, a null or a class object `from_dict()` was handed, is refused naming the key and the path, as `call:` and `bind:` refuse a target that is no text (BUG-235).
A `type[X]` field takes a class object, since its value is the class; a tag only names the class to build.
A path that names nothing is a `TypeCoercionError` and a module that fails while it is imported a `SymbolImportError`, both naming the path and where it stands ([above](#a-path-names-nothing-or-a-module-fails)).

### One reader, one wording

The three refusals of a class path read alike wherever the path stands, each message keeping its subject, `from the 'class' key at 'db'` for a tag or a `class:` spec and `at 't'` for a `type` field (`exceptions._class_path_where`):

- nothing answers to it: `Cannot import class 'nope.Nothing' from the 'class' key at 'db': Cannot import 'nope.Nothing': no importable module found in path. Use a fully-qualified dotted path, e.g. 'mypackage.MyClass'.`;
- it names no class: `Cannot coerce 'os.path.join' from the 'class' key at 'db': expected a class, got 'function'.`;
- a module on it fails: `Cannot import class 'pkg.Thing' from the 'class' key at 'db': Cannot import 'pkg.Thing': error loading module 'pkg': …`, a `SymbolImportError`.

The `type` field's reader used to repeat the tag's step for step in other words: a tag naming nothing pointed at `'mypackage.mymodule.MyClass'`, and one naming a function said its value "must be a class path, but 'os.path.join' resolved to 'function', not a class".
The `type` field's wording was kept, since the codebase already spoke it: its factories already lived on `TypeCoercionError` and carry the reason a union's line gives ([construction](construction.md#a-union-refusal-names-each-variants-reason)), and `'mypackage.MyClass'` is the example the class flag's help gives and the shortest published path `dump()` writes ([above](#a-path-names-the-module-that-publishes-the-object)).

Until BUG-235 two functions read a tag.
The `Any` node and the Callable field imported the path themselves, so a tag that is no string escaped as Python's `AttributeError`, and an unimportable one as a bare `SymbolNotFoundError` naming no field; the union's reader wrapped a module that fails into the `TypeCoercionError` a typo gets.
The pre-readers that import a tag before construction (`_tags._tag_named_struct`, `_tags.import_tagged_classes`) leave every failure to it, a tag that is no string included.

### A path naming the running script imports a copy

A script runs as `__main__`, so a path naming it by its file's module name, `myapp.SQLiteConfig` from `uv run myapp.py`, imports the file a second time as the module `myapp`, whose classes are copies of the `__main__` ones the script's types name.
The copy is refused where a tag or a `type[X]` value must name one of those classes, and the refusal says why: `'myapp.SQLiteConfig' is a copy of __main__.SQLiteConfig: the path imports the running script a second time, under another name. Define the classes in a module the script imports.` (FEAT-67).
The three refusals that meet it, a union's tag (`tag_fits_no_variant`), a struct field's tag (`tag_not_a_subclass`) and a `type[X]` value (`not_a_subclass`), each ask one helper, `_import.script_twin`, and spell the sentence through one function, `exceptions._a_copy_of_the_script`.

The script is the file `sys.modules["__main__"].__file__` names: absolute under `python myapp.py`, `python -m pkg.myapp` and a host framework's script alike, where `sys.argv[0]` is relative and `__main__.__spec__` is set only under `-m`.
A module is the script's copy only when its `__file__` is that file, so a `myapp` elsewhere on the path is not taken for it, and `__main__` with no file, an interactive session or a frozen app, gets no sentence.
The sentence is given only where the script's own class, the one `__main__` holds under the copy's qualified name, would have been taken: moving the classes out of the script would not help a class the field refuses either way.

Rejected: **offering `__main__.SQLiteConfig` as the tag**, which builds, but reads back only while that one script runs, as a dump written from it already does; the fix that holds under every entry point is the module the script imports, as `examples/readme/` does with `db.py`.
Precedent (read): pickle meets the same double import and answers with a bare `AttributeError`; Hydra's `_target_` has the same trap, unexplained.
