# User guide

For the people who check documents, and for the administrator who looks after the install.

## Your day in three steps

1. Open **Approve**. The *To do* list holds only what needs a person. Everything else went through on its own and is under *Exported*.
2. Open a document. The page is on the left, what was read is on the right, and the problems are listed at the top.
   Click a problem to jump to the field; click a field to see where on the page it was read.
3. Fix what is wrong, then **Save and check**. When nothing is left to check, **Approve and send**. The next document opens by itself.

Press Ctrl+Enter (Cmd+Enter on a Mac) to save or approve without the mouse.

## What the labels mean

| Label | Meaning | What to do |
|---|---|---|
| Needs review | A check failed or a value is uncertain | Fix it, or approve anyway |
| Not delivered | Approved, but the ERP or the folder refused it. The reason is on the document | Fix the cause, then *Try sending again*. Outages are retried automatically |
| Failed | The file could not be read, for example because it has a password | Ask the sender for another copy, or *Read again* |
| Exported | Sent. The number of the record in your ERP is shown when the ERP returns one | Nothing |
| Rejected | Somebody decided not to send it | Nothing. It can still be edited and approved |
| Ignored | Not a kind of document this install handles | Check now and then that nothing useful lands here |

A red field has an error, a yellow one a warning or a value the model was not sure about.

## Saying what is wrong

Instead of correcting values one by one, say it in your own words under **Your feedback**, for example *the order number is the one beside "Your reference"*, and press **Read again with this**.
Pick a field if it is about one, and change *It is a* if the document was taken for the wrong kind.

The document is read again, which takes about as long as the first time. Then you see an answer to every point, and exactly which values changed:

| Label | Meaning |
|---|---|
| Followed | The reading was changed as you said, or already agreed |
| Not followed | The answer says why, for example because the page shows something else. Correct the value yourself if you know better |

Values you typed yourself stay as you typed them. If the new reading fails, the earlier one is kept.

An administrator can press **Keep as a rule for all documents**. The point is then added to `field-rules.md`, where it can be edited.

A document that was already sent cannot be read again.

![Feedback on an invoice](images/feedback.png)

## Instructions: how your documents are read

Under **Instructions** an administrator writes in plain words what a new colleague would need to know. Everyone can read it.

- **company-context.md**: who you are, whom you deal with, how your documents work. *We are the buyer on invoices, never the supplier. Dates are day first.*
- **field-rules.md**: how single fields are read. A heading names the field, the text below it says how: `## po_reference`, then *Take the number beside "Your reference".* Click a field on the right to start a rule for it.
- Up to three more files, for example one for a difficult supplier.

The box **How it is understood** shows which headings were recognised as fields or kinds of document. Other headings apply to the whole document.

A saved file counts from the next document on. Documents that wait and were read before can be read again with one click. **Earlier versions** shows every version, with who saved it; any of them can be restored.

Instructions say how to read, not what to check or where to send. New fields, checks and outputs are changed in the configuration.

![The Instructions page](images/instructions.png)

## Layouts: groups, rules and corrections

**Layouts** shows the documents that were read, grouped by the form they are printed on. Who sent a document plays no part.
In each group the framed page is the example: the first rules were drawn from it. They read every other page of the group, and each value is compared
with the entry of that document.

Open a group and choose a document. Green text was read by a rule, orange text differs from the entry. Click a value to see its rule, then say what happened:

- **We read it wrong.** Give the right value, or mark it on the page, and choose what should hold from now on:
  - the value stands in another place on this form,
  - an abbreviation means something (*SKD means skid*),
  - words on the page settle it (*liftgate required* means yes),
  - an empty place means something (*prepaid*, or the shipper that is printed on the form),
  - or only this document is corrected and no rule is made.

  Choose whether it holds for this layout or for all layouts. A rule for one layout wins over a rule for all. Before you approve, the rule is tried on every
  document and you see which values turn right and which would turn wrong. A rule that would make one wrong cannot be approved.
- **The paper is wrong.** The value stays as printed. Ask the sender, or accept it. This never becomes a rule. If a second copy with the same number came in, the
  page says where the two differ.

Text that is printed on the page but read by no rule is listed below the values. Click it to say what it is.

A form that is not clear enough is put in no group and nothing is guessed: choose its layout yourself. Every approved change is listed with who made it and
what it changed. Undo takes back the last change, and any taught rule can be removed.

The page helps you see and teach the rules. It does not change entries, approve documents or send anything. Reviewers can teach, viewers can look.

![A layout with one value being corrected](images/layouts.png)

## Choosing the right record

If IntakeFlow does not know which customer, vendor or item is meant, press **Choose** and search your records.
Leave **Remember this** ticked and the same text from the same company is matched by itself from then on.
Every remembered match is listed under **Learned matches**, with who taught it and how often it was used.
Remove a wrong one there and it stops at once. A remembered match never quietly overrides your ERP: when the two disagree, the document waits for a person.

## Approving with open errors

You can. You are asked to confirm, and your name and the open errors are kept in the document's history.

## When a document cannot be edited

Once a record was created in the ERP, change it there. IntakeFlow locks its copy so that the two cannot drift apart.

## Adding documents by hand

Open **Add documents**, drop the files or press **Choose files**. PDF, TIFF, PNG, JPG, Excel, Word and CSV work.
Each file is a document of its own. Tick *These files belong together* and they count as one message, so an invoice, packing list and bill of lading are checked against each other.

## Tabs for clients

The sidebar on the left holds one tab per client. Each has its own documents, instructions, layouts and dashboard, and nothing in one tab
is seen in another. The number beside a name says how many documents wait there. The arrow at the top
folds the sidebar to a narrow strip of icons, for example before showing the screen to a client: the names of the others are then not visible. The choice is remembered in this browser.

Administrators add a tab with **+ Add a tab**: type a name and pick the kind of documents. **Settings** inside a tab renames it. New tabs
start with invented reference lists from the template, so replace those before real use.

## For administrators

**People.** Add people under Settings. *Can view* reads only; *Can review* also corrects, approves and uploads; *Administrator* also manages people, keys and reference data, and writes the instructions.
With single sign-on, people get an account the first time they sign in.

**Reference data.** Tables that come from a file can be replaced under Settings. A file without the columns the checks use is refused, and the previous file is kept next to the new one.
Tables read from the ERP refresh by themselves. If the ERP cannot be reached, the last good copy is used and Settings says so.

**API keys.** One per system, so each can be revoked by itself. A key is shown once.

**Dashboard.** *Sent without a person* counts documents nobody opened, out of all documents read. *Time saved* counts only those, at the minutes per document set in the configuration, so it is a low estimate.
Where every document is approved by a person, the dashboard shows *Right the first time* instead: documents approved without a correction or feedback.

**Daily limit.** If the install has one, reading stops for the day once the estimated model cost reaches it. New documents wait and are read after midnight. The Approve page says so.

**Deleting data.** Originals are deleted after the number of days shown under Settings, except those still waiting for a person.
