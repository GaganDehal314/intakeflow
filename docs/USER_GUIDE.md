# User guide

For the people who check documents, and for the administrator who looks after the install.

## Your day in three steps

1. Open **Documents**. The *To do* list holds only what needs a person. Everything else went through on its own and is under *Exported*.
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

Drop files anywhere on the Documents page, or press **Add files**. PDF, TIFF, PNG, JPG, Excel, Word and CSV work.
Files added together are treated as one message, so an invoice, packing list and bill of lading are checked against each other.

## For administrators

**People.** Add people under Settings. *Can view* reads only; *Can review* also corrects, approves and uploads; *Administrator* also manages people, keys and reference data.
With single sign-on, people get an account the first time they sign in.

**Reference data.** Tables that come from a file can be replaced under Settings. A file without the columns the checks use is refused, and the previous file is kept next to the new one.
Tables read from the ERP refresh by themselves. If the ERP cannot be reached, the last good copy is used and Settings says so.

**API keys.** One per system, so each can be revoked by itself. A key is shown once.

**Dashboard.** *Sent without a person* counts documents nobody opened, out of all documents read. *Time saved* counts only those, at the minutes per document set in the configuration, so it is a low estimate.

**Deleting data.** Originals are deleted after the number of days shown under Settings, except those still waiting for a person.
