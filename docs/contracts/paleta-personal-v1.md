# paleta-personal-v1

**Body-owned.** Unlike every other file in `docs/contracts/`, this one is not a copy of a contract Main owns --
Body is the source. Hogar vendors a byte-identical copy at `hogar/static/paleta-personal.css`, checked against
this file's own sha256 by Hogar's `tests/test_paleta_compartida.py`. Main may keep its own read-only copy, the
same way it holds the other contracts in this directory, but Main is never the source for this one.

## What this is

One warm personal-palette surface file, `body/static/paleta-personal.css`, shared by Body and Hogar -- the two
personal (not work-product) Duna apps. Carlos, 24 Nov 2026: "the colors are not the same that in body. We should
keep an unified theme or color palette. The other products have their own Duna color, so don't mix it with
this." Carlos, 2 Dec 2026, relayed by the desk: share the Duna skeleton (type, ink, layout, components, motion,
assistant), but keep a personal palette for Body and Hogar, never Duna's business-product table
(diseno-unificado-v1's #F7F6F2/#171614).

## Tokens

Seven custom properties, light value then dark value. Every other colour token Body or Hogar uses (ink, accents,
marks) is each product's own and never belongs in this file.

| Token | Light | Dark | Role |
|---|---|---|---|
| `--paper` | `#F2EADD` | `#1B1815` | page ground |
| `--card` | `#FBF6EE` | `#24201C` | card surface |
| `--wash` | `#F7F1E7` | `#2A2520` | sunken / secondary surface |
| `--inset` | `#E9E0D1` | `#302A24` | inset well (bars, pills) |
| `--soft` | `#E0D5C3` | `#3A332C` | card hairline |
| `--line` | `#C7BAA5` | `#4E463C` | control border, divider |
| `--muted` | `#6B6358` | `#A99F92` | muted text |

Ink (`--ink`, `--ink2`) is deliberately not here: it is Duna skeleton, shared through the Duna look itself
(`agent-ui-v1.md`'s family, BODY-ASISTENTE-ASPECTO-LOTES-1), never through this palette file.

## Selectors

Three, and only three:

1. A bare `:root{...}` block carrying the seven light values and `color-scheme: light`.
2. `@media (prefers-color-scheme: dark){ :root:not([data-theme="light"]){...} }` -- the dark values and
   `color-scheme: dark`, so a person with no stored choice on a system-dark device gets dark before any script
   runs.
3. `:root[data-theme="dark"]{...}` -- the same dark values and `color-scheme: dark`, for an explicit dark choice
   regardless of system preference.

The light opt-out (`:not([data-theme="light"])` on rule 2) exists so a person who explicitly chose light is never
pulled back into dark by their system preference: the product's own theme script must set `data-theme="light"`
when the resolved theme is light, never merely clear the attribute, or rule 2 wins over their choice on a
system-dark device.

## Change rule

A token value change is made in `body/static/paleta-personal.css` first, bumps this file's `sha256:` line below to
match, and is posted to the hub as "Para productos" so Hogar knows to re-copy. Until Hogar copies the new file,
its own `tests/test_paleta_compartida.py` hash check goes red -- that red is the signal, not a bug in Hogar.

sha256: ce98ac0569302b533dbdfe2899590b5538b21177c902ce6ad04d3d601e4b4ccf
