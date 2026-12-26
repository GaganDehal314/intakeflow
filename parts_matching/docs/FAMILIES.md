# Part families and reviewers' instructions

## One sheet of instructions for each family

A family file (`src/partsmatch/families/*.yaml`) holds what somebody who knows the product knows. The same file is read
by people, followed by the code, and given to the model when it has to choose. There are 14: screws and bolts, nuts,
washers, threaded rod, bearings, mounted bearings, V-belts, timing belts, roller chain, sprockets, pipe fittings, valves,
O-rings and oil seals. The page shows them under **Part families**.

| Key | What it does | Example |
|---|---|---|
| `family`, `name` | the short name used in records, and the one people see | `bearing`, `Bearings` |
| `instructions` | the general knowledge, in sentences | "A C3 bearing never replaces a normal one unasked." |
| `looks_like` | the standard description | `{number} {kind}, {seal}, clearance {clearance}` |
| `reads` | which size reader applies: threads, bearing numbers, pipe sizes ... (`sizes.py`) | `bearing` |
| `facts` | the characteristics that decide the item, each with the question to ask when it is missing | `seal: {ask: 'Open, shielded (ZZ) or sealed (2RS)?'}` |
| `must_have` | without these no description settles an item; `a\|b` means either | `[number\|bore]` |
| `names` | what the thing is called. `say_if_nothing_else` holds words that count only when no better name is there | `HHCS` |
| `words` | what an abbreviation means | `{means: {seal: sealed}, say: [2RS, DDU, LLU]}` |
| `ignore` | words that decide nothing | `RIGHT HAND` |
| `assume` | what silence means. `when` limits it, `records_only` and `requests_only` keep it to one side | normal clearance, as the bearing standard says |
| `usual: true` (in `assume`) | taken only if no other item in stock fits; otherwise proposed to a person | a socket screw is usually alloy steel |
| `never_together` | combinations no real product has | black finish with stainless |
| `if_silent` (in `facts`) | a feature that is absent unless written | snap ring |
| `settled_by` (in `facts`) | sizes that say the same as the number | 25x52x15 for 6205 |

`_shared.yaml` holds what all families share: materials, fillers, abbreviations and maker names.

**Change or add one:** put a file into your company's `families/` folder. The same file name replaces the built-in
family, a new name adds one. Then run `partsmatch check`. If the new product has sizes that none of the readers in
`sizes.py` knows, a reader has to be written; that is the only case that needs code.

A product without a family is still handled: it is matched by number, or by words, and by words always goes to a person.

## Reviewers' instructions: the feedback layer

When a line did not go as it should, the reviewer picks the right item. A box then opens with a suggested instruction,
which can be changed or replaced with any sentence about what the description of a part looks like or means:

> "GOLDPLATE" is what this customer calls yellow zinc.
> For pipe nipples without a schedule we always mean schedule 40.
> Always ask for the clearance of 6300 series SKF bearings.

1. **Understood.** The model turns the sentence into effects code can carry out, and the page shows them in plain
   words. If it cannot, it says so and nothing changes.
2. **Tried.** The effects are applied to the line that went wrong and to every match people have confirmed so far. The
   page shows what would change.
3. **Refused if it does harm.** An instruction that would turn a confirmed match into another item cannot be switched on.
   It can be reworded, or kept to one customer.
4. **Switched on.** Waiting documents are matched again at once. It applies from then on and can be switched off at any
   time. Who wrote it, when, and the case it came from stay with it.

| Effect | Meaning |
|---|---|
| `means` | a word stands for certain facts |
| `ignore` | a word says nothing about the item |
| `assume` | when a fact is not written, take this value |
| `ask` | never pass such a line without a person unless the fact is written |

Each effect can be limited by facts, by maker, or by the start of a number (`63*`). The sentence is also given to the
model whenever it has to choose among items of that family.

An instruction that has proven itself for everybody belongs in the family file: copy its words there and switch it off.
