# API

Everything the review screen does goes through this API. Make a key under **Settings → API keys** and send it with every request:

```
Authorization: Bearer ifk_...
```

A *viewer* key reads. A *reviewer* key also uploads, corrects, approves and rejects. Managing people, keys, reference data and instructions needs an administrator who is signed in.

## Send a document, wait, fetch the result

```bash
curl -H "Authorization: Bearer $KEY" -F files=@po.pdf -F sender=dana@example.com https://intake.example.com/api/upload
# 202 {"upload_id": "3f...", "status": "queued"}

curl -H "Authorization: Bearer $KEY" https://intake.example.com/api/uploads/3f...
# {"status": "done", "documents": [{"id": "a1b2...", "status": "exported", "number": "4500-7781", ...}]}

curl -H "Authorization: Bearer $KEY" https://intake.example.com/api/jobs/a1b2...          # all values, checks and history
curl -H "Authorization: Bearer $KEY" -OJ https://intake.example.com/api/jobs/a1b2.../output  # the export file
```

Uploads are stored before the answer is sent, so a restart does not lose them. Up to 20 files of 32 MB each. Files sent together count as one message.

## Endpoints

| Method and path | Role | Purpose |
|---|---|---|
| `GET /health` | none | 200 when the server and database work |
| `POST /api/upload` | reviewer | `files` (repeatable), `sender`, `subject`, `body`. Answers 202 |
| `GET /api/uploads/{id}` | viewer | `queued`, `working`, `done` or `failed`, and the documents found |
| `GET /api/jobs` | viewer | `status` (comma separated), `search`, `document_type`, `limit`, `offset` |
| `GET /api/jobs/{id}` | viewer | One document. `version` guards against overwriting someone else's edit |
| `GET /api/jobs/{id}/file` | viewer | The original as PDF |
| `GET /api/jobs/{id}/pages`, `/pages/{n}.png` | viewer | Pages, and where each value was read |
| `GET /api/jobs/{id}/output` | viewer | The export file |
| `POST /api/jobs/{id}/document` | reviewer | `header`, `lines`, `notes`, `version`. Checks run again |
| `GET`, `POST /api/jobs/{id}/match` | reviewer to change | Search and choose the ERP record for `where`, optionally `remember` it |
| `POST /api/jobs/{id}/approve` | reviewer | `accept_errors: true` to send with open errors |
| `POST /api/jobs/{id}/feedback` | reviewer | `points` (each `text`, optionally `field`), `document_type`, `version`. Reads the document again and answers 202; the answers and changed values come with the document |
| `POST /api/jobs/{id}/feedback/{point}/rule` | administrator | `text`, `field`. Adds the point to `field-rules.md` |
| `POST /api/jobs/{id}/reject`, `/retry` | reviewer | Reject with a `reason`; read again |
| `GET /api/instructions`, `/{name}`, `/{name}/versions` | viewer | The instruction files, one as Markdown, its versions |
| `PUT`, `DELETE /api/instructions/{name}` | administrator | `text`, `based_on` (the version you started from), `note`. 409 if someone saved in between |
| `POST /api/instructions/apply` | reviewer | Read the waiting documents again that were read with older instructions |
| `GET /api/stats?days=30` | viewer | Dashboard figures |
| `GET`, `DELETE /api/learned` | reviewer to delete | Learned matches |
| `POST /api/reference/reload` | reviewer | Read the reference tables again, for example after a nightly export |
| `GET /api/settings` | viewer | What this install does. Never contains secrets |

Errors are JSON: `{"detail": "..."}`. **409** means the document changed in the meantime, or its state does not allow the action; read it again before retrying.

`INTAKEFLOW_API_TOKEN` in the environment also works as a key with reviewer rights, for installs managed by script.
