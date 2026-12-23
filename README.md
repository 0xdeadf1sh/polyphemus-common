# polyphemus-common

Shared specifications and working rules for the Polyphemus suite, four repositories
that between them implement one physiology, one model contract and one link.

| Repository | Role |
| --- | --- |
| [polyphemus-sim](https://github.com/0xdeadf1sh/polyphemus-sim) | Behavioural simulator; generates the synthetic traces the model pretrains on |
| [polyphemus-ai](https://github.com/0xdeadf1sh/polyphemus-ai) | Training and ExecuTorch export; produces the model artifact and its descriptor |
| [polyphemus-android](https://github.com/0xdeadf1sh/polyphemus-android) | The Android app; reads the CGM, runs inference on device, owns the patient's data |
| [polyphemus-kde](https://github.com/0xdeadf1sh/polyphemus-kde) | A KDE Plasma wallpaper and panel widget showing what the phone pushes over the link |

The suite was formerly named T1DM. Polyphemus was formerly named T1DMDROID.

> [!CAUTION]
> Research use only: not a medical device, not clinically validated, and never to be used for
> treatment or insulin-dosing decisions.

## Why this exists

Some facts are needed in more than one repository: the five-minute grid, the
physiologic units, the Kovatchev risk transform, the curve mathematics, the
forecast layout, the model contract the app decodes against, the shape of the
cache the model pretrains on, and the link the phone pushes over. Each is
written down once, here. A project that
needs one keeps a stub at the path its readers expect, pointing back.

Duplicated facts drift. Both copies are correct the day they are written and
disagree later, silently: the software keeps working and one side is wrong.

The obligation runs both ways: a change in one of the four projects that
contradicts something written here is also a change to this repository.
Everything here is present tense and describes the suite as it stands.

## Contents

```
CLAUDE.md          working rules and the suite map
SPEC/
  invariants.md    the grid, units, risk spaces, curve semantics, forecast layout
  inference.md     the model contract: checkpoint, graph, decode, constants
  cache.md         the pretraining cache: row geometry, tails, arrays, meta
  link.md          the link: pairing, session crypto, record layouts
  zoo.md           the zoo descriptor, window inputs, conformal band offsets
scripts/
  check-no-copies.sh   fails when a specification has been copied into a project
  check-claudisms.py   fails when a document or visible string breaks the wording rule
PROJECTS/
  polyphemus-sim.md       per-project working knowledge: constraints, traps, gates,
  polyphemus-ai.md        and the conventions each project's author follows
  polyphemus-android.md
  polyphemus-kde.md
skills/
  enter-project/            orientation ritual before working on a sister project
  shared-contract-change/   protocol for changing anything shared
  common-boundary/          what may and may not be published here
  ascii-ui-text/            which characters a visible string may use
```

## Use

The four projects are sibling checkouts of this one:

```
├── polyphemus-common     <- you are here
├── polyphemus-sim
├── polyphemus-ai
├── polyphemus-android
└── polyphemus-kde
```

Work begins here, so the shared rules are in hand before any code is. `CLAUDE.md`
maps the suite and lists each project's local rules and gates;
`skills/enter-project` is the ritual for picking one up.

`SPEC/invariants.md` closes with three lists: **known deviations**, where an
implementation disagrees with the specification; **accepted divergences**,
differences that are deliberate; and **open questions**, where the specification
is not yet decisive.

## License

MIT.
