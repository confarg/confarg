# Front-ends converge in three layers

[Cross-channel parity](../invariants.md#cross-channel-parity) was read, one ticket after another, as "an adapter answers every argv the way vanilla does, down to who words a refusal".
A review of two months of tickets counted 64 of 305 bugs on that reading, and each fix added a per-host seam to the loop that reads argv.
The reading went past what parity was written for, and no comparable library promises it.
What the five front-ends owe each other is three different things, held to three different bars.

| Layer | What it promises | Whose it is |
|---|---|---|
| Capability | everything in the closed list below can be done from every front-end's command line, by some spelling | confarg's; a gap needs the maintainer's approval |
| Meaning | an argv a front-end accepts builds what that front-end's documented spelling says, and no token is read twice or dropped | confarg's; no exception |
| Spelling and refusal | how a value is typed, and who refuses invalid input, in which words, in which order, by an exit or an exception | the host framework's |

The three channels (files, environment, command line) are not concerned: between them, parity stays as the invariant states it.

The layers describe the adapters, which serve a **foreground** configuration: one tweaked run by run from the command line, where `--help` and completion decide, and both need the flags registered with the host.
A **background** configuration, always loaded and the same across an application's commands, needs neither.
It is better read off argv ahead of the host's parser, by vanilla's grammar and with no registration, the rest handed to the host: `load_known()` and `merge_known()` do that ([reading beside a host](../cli-parsing/reading-beside-a-host.md#reading-beside-a-host)).

Vanilla `load()` has no help of its own: help and completion are the host's, so they come with an adapter.
A `--help` or `-h` it refuses, naming no field, therefore names the adapters in its message (`exceptions._help_hint`, on the three refusals such a token meets), rather than leaving a newcomer with a missing field `help`; a field named `help` keeps the flag.
Precedent: git and pip name the alternative in their unknown-option errors.

## Capability

The list is closed, so that it is read neither wider nor narrower than it is:

- set a leaf at any path, a nested field, a collection's element and a dict's key included;
- set a collection whole, append to it, delete from it;
- write any value as a `${...}` expression;
- cast a value;
- name the class or the callable a node is built from;
- mount a config file.

The test is whether a user can get the value into the configuration from this front-end's command line **at all**.
Whether the same keystrokes do it on every front-end is the spelling layer.
A whole-value JSON token is a spelling, not a capability: click and typer decline it on a fixed-arity flag because `--pair 13 42` reaches the same value ([CLI adapters](../cli-adapters/whole-value-flags.md#whole-value-flags)).
The generated differential suite checks the layer for the kinds its tables carry, since it spells each value per front-end with that front-end's own encoder ([testing](../testing.md#the-differential-suite)).

"The host does not accept it" is not a reason by itself, because a host's default behaviour is what decides what it accepts.
Every host refuses a `${name}` on a `Literal` flag by default, and each adapter lets it through all the same ([expression-tolerant choice gates](../cli-adapters/parity.md#expression-tolerant-choice-gates)).
So before a capability is declared unreachable on a host, these are tried in order, and what each one gave is recorded in the feature's note before the next is claimed:

1. the host's native registration;
2. the host's own extension point, a custom type, a converter or an action (the choice gates);
3. a narrow rewrite of the argv the host parses ([a flag that stands bare](../cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare));
4. another spelling on that host, documented;
5. unreachable on that host, with the maintainer's approval and a line in [limitations](../limitations.md) naming the file or the variable that does it instead.

One bound holds on every rung: none may make confarg's loop learn how the host binds the host application's **own** parameters.
Confarg cannot read that off its registration, and asking for it one case at a time is where the seams came from.

## Meaning

Two parsers read one argv on an adapter: the host, with the flags confarg registered, then confarg's loop ([argv is the only writer](../cli-adapters/model.md#argv-is-the-only-writer)).
They mean the same thing when the loop reads each confarg flag by what confarg's own registration made the host bind.
That is a count the loop is given before it reads, not a question it asks the host afterwards:

- on click and typer a multi-token flag is registered one token per occurrence, so `--xs 1 a.txt` sets `xs` to `[1]` and leaves `a.txt` to the host, and `--xs 1 --xs 2` is the list;
- on click and typer a fixed-arity flag is registered with its exact count and no whole-value form, so `--pair [1,2] 3` is two items, the first of which is no `int`;
- on argparse the value half of `--xs=1` is all the flag binds, so the tokens after it are the host's;
- on argparse a run ends where the parser itself ends it, at a `-v` it reads as an option, so `--tags a -v b` gives `-v` and `b` to the host.

Each adapter reads the count off the `nargs` it gave its framework, and the loop reads every confarg flag that way (BUG-332, BUG-346, [the adapter model](../cli-adapters/model.md#a-flag-is-read-by-what-the-host-bound-to-it)).
Asking the argparse parser which token it reads as an option is no question about the host's parameters: it is argparse's tokenizer, which changed its reading of a negative number in Python 3.14, so only the parser can answer it for the Python it runs on.

Where click binds an exact count of several tokens to a fixed-arity flag, they are its positions.
Rejected: *positions wherever a host bound several tokens*, on argparse and cyclopts too; their greedy run already agrees with vanilla's reading, the whole value then the stray it refuses, and the rule would make argparse accept `--spair '["a","b"]' c` that vanilla refuses.

On an adapter, confarg stops reading at the first bare `--`.
All four hosts give what follows it to the application's positionals, so nothing after it is a confarg flag, and every reader of argv stops there, registration's scans included.
Vanilla has no host and keeps refusing the token.
A `--` click took as an option's value is not followed: confarg refuses that command line, and `--host=--` spells the value ([the adapter model](../cli-adapters/model.md#the-hosts---)).

One double reading is accepted: a host option that misses its value, on click and typer.
In `--name --host y` click binds `--host` to `--name` and confarg reads `--host y` as its own flag.
The input is a mistake, click does the same between two of its own options (`--name --verbose`), and confarg cannot know that `--name` takes a value without learning the host's parameters.
`--name=--host` is the spelling that says what is meant.

Rejected: *refusing whenever a host parameter's value is a token confarg read as a flag*, because it needs no per-host code but refuses `--name=--host --host y`, which is unambiguous.

## Spelling and refusal

How a list is typed, how many tokens a flag takes, what `=` binds and where flags may stand follow the host, so that confarg's flags answer as the host application's own do ([a divergence leans towards the backend's own idiom](divergence-leans-to-the-backend.md#a-divergence-leans-towards-the-affected-backends-own-idiom)).
A spelling one front-end declines is written in [limitations](../limitations.md); it needs no approval as long as the capability stays reachable there.

Invalid input is refused by whoever meets it first, in their words:

- a bare one-token flag gets the host's "requires an argument", where vanilla raises `ConfargError`;
- a `Literal` or `Enum` flag given a value outside its domain gets the host's choice error at parse time, where vanilla's `merge()` keeps the token and `build()` refuses it;
- an argv holding two refusals names whichever the host meets first, and `--help` beside a refused flag shows help or not as the host orders them.

The one requirement is that invalid input is refused by someone, with an error: never accepted with another meaning.

Cost: a caller catching `ConfargError` around an adapter's `from_*` gets the host's exit or exception for the input the host refuses, and a refusal reads differently from one front-end to the next.

## What is a defect

A defect, on the adapters:

- an accepted argv that builds something else than its documented spelling says;
- a token read twice, or dropped;
- a capability with no spelling on a host;
- help or completion offering what is then refused.

Not a defect:

- who words a refusal, the order of two refusals, an exit where vanilla raises;
- a vanilla spelling a host refuses with an error, when that host has another spelling for it;
- how a host treats its own parameters.

## The alternatives

Rejected: *full parity, every divergence a bug*, the reading above.
It is the only bar no precedent sets, and its cost was a third of the adapter tickets.

Rejected for now: *one reader inside the host*.
The flags stay registered, for help and completion, and the host's parse is wrapped so that confarg's loop takes its tokens out of argv before the host parses the rest.
A prototype with the real registration and the real loop works on all four hosts, completion included, and it removes double reading as a class.
It was not taken because confarg's flags would then answer by vanilla's grammar on every host:

- a list's run swallows what follows it, so `--xs 1 2 a.txt` and `--xs 1 2 -v` give the host's positional and its short option to `xs`;
- the host no longer checks a choice, so `--color green` is refused at build, in confarg's words;
- click's help describes its own list spelling while vanilla's is the one read.

It stays the fallback if double reading keeps producing tickets under the rule above; the [questions board](../../todo/questions/README.md) holds the review.

Rejected: *fewer hosts*.
Dropping cyclopts closed no open ticket, and dropping click and typer gives up the two frameworks whose own idiom is furthest from vanilla's, which is what the spelling layer is for.

Precedents: none promises identical behaviour on several host frameworks.
jsonargparse, tyro, simple-parsing and cyclopts are the parser, with no host.
pydantic-settings registers through an argparse-shaped host's own methods and lets the host bind and refuse.
typed-settings generates options for argparse and click and promises no identical behaviour across the two.
hydra's overrides are single `key=value` tokens an application's parser can hand over whole, which confarg's multi-token flags are not.
