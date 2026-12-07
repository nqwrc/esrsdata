# Reading the reports: instructions for a first-time annotator

Written 2026-08-08. You need no background in climate reporting, accounting or
programming to follow this. It assumes you have never seen this project before.

Read it once through before you start. It is about twenty minutes of reading for
several hours of work, and the reading is what stops the work being wasted.

---

## 1. What this is

Large European companies now have to publish a sustainability report every year.
Somewhere inside each one there are numbers for how much greenhouse gas the
company emitted. Those reports are published as web pages - thousands of them,
in twenty-odd languages, laid out however each company felt like.

We have written a program that tries to find those numbers automatically. The
obvious question is whether it is any good, and there is only one honest way to
answer it: get a **human** to find the same numbers by reading the reports, then
compare. The set of human-found numbers is called the **gold set**, because it
is the standard everything else is measured against.

You are being asked to be that human, for some of it.

## 2. What you are actually doing

Ten companies. Five numbers each. Fifty numbers in total, of which some are
already done.

For each number you will:

1. read the report on screen, inside a small program that pages through it;
2. point at the exact place the number appears;
3. type the number as it is printed;
4. confirm two things the program works out for you.

The program records where you pointed, precisely enough that anyone can later
open the original document and check. That is the entire point: not just the
number, but provably where it came from.

## 3. The one rule

**Never guess, and never let a computer tell you the answer.**

If you cannot find a number, say so - there is a key for that, and "I could not
find it" is a genuinely useful answer that we count and use. If you are not sure
you are looking at the right number, back out and leave it. Nothing bad happens.

A wrong number that looks reasonable is far worse than a missing one, because
every later check will pass it. You are the last line of defence, and the only
one. That is not a figure of speech: for five of these ten companies, the
automatic checks literally cannot verify your reading, and the project's
published limitations will say so.

## 4. The five numbers you are looking for

Do not worry about what they mean in detail. What matters is telling them apart.

| Name on screen | In plain words | Unit |
|---|---|---|
| `scope1` | Emissions from fuel the company burns itself - its boilers, its vehicles | tonnes CO2e |
| `scope2_location` | Emissions from electricity it buys, counted using the **average local grid** | tonnes CO2e |
| `scope2_market` | Emissions from the same electricity, counted using the **contracts it signed** | tonnes CO2e |
| `scope3` | Everything else - suppliers, transport, customers. Usually much the biggest | tonnes CO2e |
| `energy_total` | Total energy consumed. **Energy, not emissions** | MWh |

The two Scope 2 numbers are the pair most often confused. They are two ways of
counting the same electricity, they appear next to each other, and they are
usually different numbers. Read the label, not the position.

**A unit from the wrong family means you are on the wrong line.** If you are
labelling a Scope number and the unit is MWh, or labelling energy and the unit is
tonnes, stop and look again. This catches a real mistake, reliably.

Units are printed in many forms - `t CO2e`, `tCO2eq`, `kt CO2e`, `tonnes CO2
equivalent`, and the same variety for `MWh`, `GWh`, `kWh`, `GJ`. All fine. Type
what the document prints; the program converts.

## 5. The mistake this whole exercise exists to prevent

**The year.**

Every one of these tables prints several years side by side - this year, last
year, sometimes a baseline from 2019. You want exactly one of them: the year the
report is *for*. The program prints that year at the top of the screen, on every
single row, as `period_end`.

Do **not** assume it is the first column, or the last. In one report already
done, the emissions table runs oldest-year-first and the energy table runs
newest-year-first - in the same document, a few pages apart.

This is the single most common way to get one of these wrong, and it is invisible
afterwards. A number lifted from last year's column is a real number, in a real
cell, printed by the company, and everything downstream will accept it happily.
Checking the column heading against `period_end`, every time, is most of the job.

## 6. Setting up

Open PowerShell in the project folder and run one line. It is long; copy it
whole.

```bash
.\.venv\Scripts\python.exe scripts/annotate_gold.py data/evaluation/fy2024_2025_gold_working.csv --annotator "YOUR NAME HERE"
```

Put your own name in the quotes. It is recorded against every row you produce,
which is deliberate - it is how we can later tell two readers apart.

If it starts, it tells you how many rows are left and opens the first one that
is not done yet. You do not choose the company: it works through the worksheet
in a fixed order, five numbers per company. `s` moves past a row you do not want
to do now. If you are dropped straight back to the PowerShell prompt, it did not
start; ask before improvising.

## 7. The screen

Each row opens with a header like this:

```
==============================================================================
12/50  SKAGI HF.  IS  FY2025
concept scope1   canonical unit tCO2e   period_end 2025-12-31
climate region 2100..2351, 251 blocks
==============================================================================
```

Read it every time. `concept` is which of the five numbers is being asked for
right now, and `period_end` is the year you want. The header scrolls away once
you start paging, so take it in before you move.

Below it, the program lists the places in the report where this concept is
mentioned, in the order they appear in the document, marking with `#` the ones
that have a figure nearby. That list is a convenience, not a recommendation -
the right answer is often not the first entry, and sometimes not on the list at
all. It has not judged anything.

Then it shows the report itself, a screenful at a time. Each line is numbered.

## 8. The keys

At the paging prompt:

| Key | Does |
|---|---|
| `Enter` | next screenful |
| `p` | previous screenful |
| `g137` | jump to line 137 |
| `/scope 1` | search forward for text (no space after the slash) |
| `137` | **anchor** line 137 - this is the one that commits |
| `a` | record this number as not found |
| `s` | skip this row for now, decide later |
| `q` | save and quit |

The difference between `g137` and `137` matters: the first just moves you there
to look, the second says "this is the line with the number on it" and starts
recording. Moving is free; anchoring is the commitment.

Ctrl-C also saves and exits. Your work is written after every single decision,
so you can stop whenever you like and pick up where you left off.

## 9. Recording a number

Once you anchor a line, the program shows you what it found there and asks four
things in order.

```
  value exactly as printed (empty or ! to go back)>
```

Type the number **exactly as the document prints it**, including its own dots,
commas and spaces: `80.604,7` if that is what is on the page, not `80604.7`. It
has to match the document character for character, because it is stored as
evidence. If what you type is not in that line, the program says so and takes
you back - that usually means you anchored the wrong line.

```
  unit exactly as printed - Enter for 't CO2e' (! to go back)>
```

It offers the unit it read off the row label. Press Enter to accept, or type the
right one.

**Look above the column as well as at the row.** If the table is headed `kt CO2e`
- kilotonnes - then a printed `12,3` means twelve thousand three hundred tonnes,
and you must type `kt CO2e` here so the program can scale it. Getting this wrong
is off by a factor of a thousand and nothing later will catch it. The program
shows you the scaling it applies before you accept it.

```
  canonical 80604.7 - accept, type the correct one, or ! to go back>
```

This is arithmetic, not judgement: your printed figure rewritten in a plain
computer-readable form. Glance at it - same digits, decimal point where you
expect - and press Enter.

```
  notes (optional)>
```

Anything you want a later reader to know. Press Enter for none. Use it when
something was ambiguous, when the table was strange, when you hesitated. Notes
cost nothing and are read.

**`!` at any of these prompts abandons the whole thing and writes nothing.** Use
it freely. Backing out is always safe.

## 10. When the number is not there

Not every company reports all five. `a` records that, and asks optionally why.

Before you press it, **actually look**. The program's search is a crude word
match and it has blind spots we know about:

- some reports write the scopes in their own language - French `champ
  d'application 1`, `périmètre`, Spanish `ámbito`, Dutch `bereik`;
- some are converted from PDF and break words across lines, so `Scope 1` is
  physically `Scope` then `1`. The search handles that now, but the words may
  still be split in ways that surprise you;
- one company's number might sit in a table with no label near it at all.

**Some text cannot be searched at all**, and the program tells you when. If the
header says something like `19 private-use glyph(s) in 18 block(s)`, that report
was converted in a way that replaced real characters with codes meaning nothing
outside its own embedded font. They show on screen as boxes or question marks.
No search you type will ever match them, so in those filings a search that comes
back empty proves nothing whatsoever - page through and look with your eyes.

If the program says a concept is **"not located"**, that is the tool admitting
its own blind spot, and never evidence of absence. Page through the section
before concluding.

A wrongly recorded absence is a real problem: it makes the automatic extractor
look like it invented a number it in fact found correctly. But a *correctly*
recorded absence is valuable data. Look properly, then answer honestly either
way.

## 11. When you are not sure

Do not resolve it by picking the more likely one. In order:

1. `!` to back out, keep reading around the table, try again;
2. anchor it and write what you are unsure about in the notes;
3. `s` to skip the row entirely and come back;
4. ask.

An honest "skipped, ambiguous" is worth more than a confident wrong entry. Please
do not smooth over uncertainty - the reason this is being done by a person is
precisely that people can say "this is unclear" and programs cannot.

## 12. Things never to do

- **Do not open the CSV file and type into it.** The recorded location has to be
  read off the real document by the program; typed by hand it will be wrong in a
  way that looks right.
- **Do not take the number from the company's website, a PDF viewer, a press
  release or a summary.** It must come from the document in front of you. The
  same company frequently publishes slightly different figures in different
  places.
- **Do not ask ChatGPT, Claude or any other AI what the number is**, and do not
  paste the table into one. That would quietly turn this into a measurement of
  one program by another, which is exactly what the whole exercise exists to
  avoid. If you want to ask an AI how to work the program, that is fine.
- **Do not fix a row you think you got wrong by editing the file afterwards.**
  Tell someone; there is a proper way.

## 13. If something goes wrong

Nothing you can do at the keyboard will damage anything. Every row is checked the
moment it is written, against the real document; if it does not hold up it is
blanked and offered to you again, with the reason printed. The program never
alters a number, never fills anything in for you, and never marks something found
or not found on its own.

If you see `REJECTED - the row was not kept`, that is the check doing its job.
Read the reason, redo the row while the table is still on screen.

## 14. When you finish a company

Tell whoever gave you this, or run:

```bash
.\.venv\Scripts\python.exe scripts/audit_gold.py data/evaluation/fy2024_2025_gold_working.csv
```

That re-opens the documents and asks whether they agree with what you recorded -
whether the column you used really is the reporting year, whether the row label
really mentions the concept, whether the year-on-year change the table prints
comes out right from your number.

It will **never tell you what the answer should be.** If it flags a row, that is
a prompt to go and look again with your own eyes, not a correction to apply. This
is deliberate: the moment the program's reading gets written into the gold set,
the gold set stops being able to measure the program.

`PASS` means agreement. `SKIP` means that check could not run here, usually
because the report has no real table structure - that is when your reading was
the only check there was.

## 15. If you are the second reader

Some people arrive here to check work someone else already did. If that is you,
everything above still applies unchanged, plus one thing.

**You will not be shown the first reading, and you should not ask for it.** Your
file is a copy with every answer removed. This is not distrust: a person shown an
existing answer tends to agree with it, so a check that starts from someone
else's answer measures agreement with a suggestion rather than agreement between
two readings. Yours is only worth having because it is independent.

So: work exactly as if nobody had done it before you. Find the numbers yourself,
and where you cannot find one, record that. Do not try to reconcile anything.

Afterwards a comparison is run. It reports how often the two readings match, and
lists the rows where they do not - showing both answers and saying nothing about
which is right. Those rows get opened again by a person. Disagreements are not
failures on anybody's part; they are the most useful thing the exercise
produces, because they mark exactly where the document is ambiguous.

Twenty rows is enough to be worth having. The file is ordered so that the first
twenty span all ten companies rather than sitting inside the first four.

## 16. Words you will see

**Filing** - one company's report for one year.
**Concept** - which of the five numbers.
**Block / line** - one numbered piece of text on screen.
**Anchor** - the exact place you point at.
**XPath** - the program's internal address for that place. You never type one.
**Snippet** - the text saved as evidence, copied from the document.
**Canonical** - the number rewritten plainly for the computer.
**period_end** - the last day of the reporting year. **The year you want.**
**Gold set** - the human-made answers everything is measured against.
**Region** - the part of the report about climate, pre-selected so you are not
paging through four hundred pages of financial statements.

---

If anything here turns out to be wrong or unclear once you are actually doing it,
say so and this document gets fixed. It was written by someone who already knew
the answers, which is the worst possible position from which to write it.
