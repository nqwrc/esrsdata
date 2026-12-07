# Is ESRS tagging inside an ESEF filing permitted? — testing the guidance 3.5.1 reading

**2026-08-06.** One reading of ESEF Reporting Manual guidance 3.5.1 is that it independently bars
the use of taxonomies not published by ESMA. If that held, the census count of zero would be partly
*structural* rather than only behavioural, which is a materially different claim — so it was
checked before being relied on.

**The 3.5.1 reading does not hold. It points at something real, but at different provisions.**

## Why 3.5.1 does not carry the claim

**The provision is about external references, not taxonomy choice.** Its title, its single
normative sentence, its machine rule and its violation code all share one subject:
`inlineXbrlDocumentContainsExternalReferences` (ESMA32-60-254 Rev, 14 October 2025, pp. 54–55). It
belongs to a family of document-integrity rules alongside the CSS-embedding rule, the base64 image
rule and the executable-code bans. Its sibling, Guidance 4.1.6, states the mischief that 3.5.1
leaves implicit: external resources *"would make up the content of a document and would be
retrieved as part of its rendering"*. The concern is that a filed report must render completely
and identically, now and from an archive, without reaching a live host. 3.5.1 also expressly
declines to restrict outbound hyperlinks to arbitrary websites — a poor fit for a rule about whose
vocabulary may give meaning to a fact.

**The reading is self-refuting.** It requires the third sentence — *"This includes in particular
references to the taxonomy files provided by ESMA on its website or to XBRL specification files
hosted on XBRL International website"* — to attach to the prohibition and to be exhaustive. But
Guidance 3.1.2 obliges every extension taxonomy to import ESMA's remotely-hosted entry point, so
on that construction **no conformant ESEF filing could exist**. Worse: ESMA's own `esef_cor.xsd`
imports the IFRS Foundation's schema from `xbrl.ifrs.org`, putting a third host in the dependency
graph of every ESEF filing by ESMA's own construction. "Includes in particular" is exemplifying
language attached to the *exception*, whose operative test is functional — necessary to build the
extension — not provenancial.

**The Manual could not create the prohibition even if worded that way.** It is issued under
Article 29(2) of the ESMA Regulation, states that *"it does not constitute new policy"*, and lays
down an express anti-inference canon: *"if any aspect or mechanism covered by the XBRL
specifications is not specifically mentioned in this Manual, it does not mean that such aspect or
mechanism cannot be used"* (Introduction, paras 4 and 6).

**Structurally, the iXBRL document never contains an external reference anyway.** Across a
994-filing sample, every Inline XBRL document contains exactly one `schemaRef`, always pointing at
the issuer's own in-package extension. All remote reaching happens one level down, in the extension
schema — which the exception carves out.

## Where the real constraint sits, and it is stronger than "unresolved"

That reading is closer to right about the outcome than about the provision. The rules that bear
on taxonomy choice are in binding law, not guidance. All three verified verbatim against the
consolidated text (CELEX 02019R0815-20260407) on 2026-08-06:

**Article 2, definition:** *"'extension taxonomy' means the combined set of taxonomy elements and
the following collection of links, **both created by the issuer**…"*

**Article 4(4):** *"For markups set out in paragraphs 1, 2 and 3, issuers shall use the XBRL markup
language and shall use a taxonomy in which the elements shall be those set out in the core
taxonomy. Where, in accordance with point 4 of Annex IV, it is not appropriate to use elements in
the core taxonomy, issuers shall create extension taxonomy elements as provided for in Annex IV."*

**Article 5:** Member-State issuers may mark up other parts of the annual financial report only
where a taxonomy *provided by the Member State in which they are incorporated* exists;
third-country issuers may not mark up anything beyond the IFRS consolidated statements.

Read together these are tighter than the earlier framing of this document allowed. For the IFRS
consolidated financial statements, Article 4(4) offers exactly two element sources — the core
taxonomy, or issuer-created extension elements — and Article 2 forecloses the workaround by
defining an extension taxonomy as one the **issuer** created. EFRAG's ESRS taxonomy is neither.
There is no third category.

**The genuinely open door is Article 5.** Whether a Member State could satisfy it by designating an
EU-level taxonomy such as EFRAG's is the single route by which ESRS-namespace tagging inside an
in-scope annual financial report could be lawful today, and it is unresolved.

And the Regulation is silent on the subject entirely: **ESRS, EFRAG, VSME, CSRD and sustainability
appear zero times** in the consolidated text.

### A correction to how this was first reported

An earlier summary of this work said that both adversarial agents rejected the prohibition
reading. That was too strong and is withdrawn. What actually happened: the agent briefed to argue
*for* prohibition conceded the specific point about guidance 3.5.1 — *"the distinction stated in
the task is correct as a matter of Guidance 3.5.1's own text"* — and then argued that the
prohibition holds anyway through Articles 2 and 4(4) of the RTS. It returned 13 findings supporting
prohibition against 2 undermining it. The agreement between the two agents is narrow and specific:
**3.5.1 is not the operative constraint.** They disagree about whether something else is, and the
Article 2 / 4(4) argument is the stronger of the two positions on that question.

## The bundling manoeuvre, and where it actually fails

If an issuer bundled the ESRS schema and linkbases inside the reporting package, no reference would
point outside it and **3.5.1 would be satisfied on its face**. Nothing in the Manual or in RTS
Annex III forbids additional files in the package, and Taxonomy Packages 1.0 exists precisely to
remap canonical remote URLs onto in-package files.

It fails one level down, in tooling rather than law. Arelle's `isExtensionUri` classifies a
document as issuer extension content unless its URI sits under a whitelisted standard-taxonomy
prefix, and the ESEF profile's `standardTaxonomyURIs` admits only `esma.europa.eu`,
`xbrl.ifrs.org/taxonomy/`, XBRL International hosts and W3C xlink. **No EFRAG, ESRS or VSME host
appears in any of the roughly 40 authority profiles.** A bundled ESRS taxonomy would therefore be
reclassified as the issuer's own extension and inherit the full extension regime — anchoring
(`ESEF.3.3.1.extensionConceptsNotAnchored`) and dimension defaults
(`ESEF.3.4.3.extensionTaxonomyDimensionNotAssignedDefaultMemberInDedicatedPlaceholder`) — which
ESRS dimensions would not satisfy.

So: **bundling satisfies 3.5.1 and then fails elsewhere.** That is not a rescue of the 3.5.1
reading; it confirms 3.5.1 was never the operative constraint.

Two caveats kept deliberately. The validation failures are predicted from reading Arelle's source,
**not observed** — zero of 905 parsed extension schemas contain a relative-path `xsd:import`, so
nobody has ever tried this. And Arelle's whitelist is implementation, not law, though it is the
implementation that filings.xbrl.org and much commercial tooling run.

## What explains the zero

Ranked. The first two are one cluster and are jointly sufficient; nothing more exotic is needed.

1. **No obligation and no adopted taxonomy.** Article 29d of Directive 2013/34/EU, *as replaced by*
   Directive (EU) 2026/470 (in force 2026-03-18): undertakings *"shall not be required to mark up
   their sustainability reporting"* until rules are adopted in Delegated Regulation (EU) 2019/815.
   The re-enactment in February 2026 is itself proof the enabling delegated act had not appeared.
   The consolidated RTS (07.04.2026) mentions ESRS, EFRAG, VSME, CSRD and sustainability **nowhere**.
2. Filer indifference, which needs no explanation while 1 holds.
3. Technical or validation obstruction — real in tooling, but never tested by any filer.

## A methodology caveat worth publishing

The census counts namespaces of *reported facts*. That understates taxonomy **bindings**, and the
cleanest illustration is that **no filing reports a fact in an `esma.europa.eu` namespace either**,
although essentially every ESEF filing imports the ESMA core taxonomy through its extension schema.
The census claim is precise as written — no fact, dimension or unit in an ESRS namespace — and this
footnote makes the boundary of the instrument visible rather than leaving a reader to infer a
broader claim.

## Still unresolved, and who could resolve it

- **ESMA:** the intended scope of "This includes in particular" in 3.5.1, which has been untouched
  since July 2021 — before any ESRS taxonomy existed, so drafter intent on non-financial
  taxonomies almost certainly does not exist in either direction. Also whether Article 5(1) can be
  satisfied by a Member State designating an EU-level taxonomy. Also the status of the
  sustainability ESEF RTS: no Final Report located as of 2026-08-06, and ESMA's Electronic
  Reporting page still carries a stale line about publishing "later in 2025".
- **A national OAM or NCA:** whether any competent authority would accept such a filing.
  `error_count=0` on filings.xbrl.org means Arelle plus the XBRL International conformance suite —
  it is not a compliance determination, and no inference about acceptance follows from it.
- **EFRAG:** whether it regards its ESRS Set 1 and VSME taxonomies as usable before adoption.
- **XBRL International:** whether the `standardTaxonomyURIs` whitelist is a normative closed list
  or an implementation convenience. It currently operationalises exactly the closed world the 3.5.1
  reading supposed, and it sits under XBRL International's own roof rather than ESMA's — arguably
  the most consequential unexamined artefact in the whole question.

## Language for a census v1.0.1

Do **not** write that guidance 3.5.1 prohibits ESRS taxonomies. Do **not** write that ESRS tagging
is permitted today either — the Manual is silent both ways and Article 5 points the other
direction for in-scope annual financial reports.

> No filing in the ESEF corpus reports a fact in an ESRS, EFRAG or VSME namespace. This is what
> the current rules produce rather than an anomaly: CSRD digital tagging is not yet required —
> Article 29d of Directive 2013/34/EU, as replaced by Directive (EU) 2026/470, provides that
> undertakings "shall not be required to mark up their sustainability reporting" until rules are
> adopted in Commission Delegated Regulation (EU) 2019/815 — and no ESRS taxonomy has been adopted
> into that Regulation, whose Article 4(4) confines markup of IFRS consolidated financial
> statements to core-taxonomy and issuer-created extension elements, and whose Article 5 permits
> markup of other parts of an annual financial report only with a taxonomy "provided by the Member
> State in which they are incorporated". Guidance 3.5.1 of the ESEF Reporting Manual admits a
> reading on which it independently bars taxonomies not published by ESMA. We read it differently:
> it restricts references pointing to
> resources outside the reporting package, not the choice of taxonomy, and ESMA's own core schema
> references the IFRS Foundation's files remotely. ESMA has not clarified the point, and the
> question is unresolved.
