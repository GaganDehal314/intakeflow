# Security

Please report a problem privately to the repository owner through GitHub's **Report a vulnerability** form (Security tab), not in a public issue.

## How an install is protected

| Risk | What IntakeFlow does |
|---|---|
| Strangers reaching the screen | With no accounts it answers only on its own computer. Reachable from elsewhere, it asks for a sign-in; the first administrator needs a code from the server log |
| Password guessing | scrypt hashes, at least 12 characters, a pause after 8 wrong tries per address and account |
| Stolen database | Sessions and API keys are stored as hashes. Password hashes are salted. Originals and values are not encrypted by IntakeFlow: use disk encryption |
| Other websites acting for a signed-in person | SameSite cookies, a required header and an Origin check on every change |
| Hostile documents | Text from a document is only ever shown as text, scripts cannot run on the page (Content-Security-Policy), and originals open in a sandbox. Instructions written inside a document cannot call tools: the model has none and can only fill in the fields |
| Spreadsheet formulas in exports | Escaped in Excel files; `escape_formulas: true` does the same for CSV files people open in Excel |
| A stand-in SFTP server | `host_key` pins the server |
| Rules and plugins | Rule expressions run in a restricted evaluator. Plugins are ordinary code: only administrators of the server can add them |
| Duplicate records in the ERP | Every create carries a key based on the document, so a repeated delivery finds the first record |

## What leaves the install

Pages and text go to the configured model provider: the Claude API, or the company's own Amazon Bedrock or Google Vertex AI account. Finished documents go to the configured destinations. Nothing else is sent, and there is no telemetry.

## What to know

- `deploy/gcp` hosts without an open port: the only way in is a Cloudflare Tunnel, and only the named Google accounts can sign in. Keys lie in Secret Manager.
- What people write under Instructions and as feedback goes to the model provider with the document. Do not put passwords there.
- Otherwise, put a TLS reverse proxy in front, and set `auth.public_url` to the https address so that cookies are marked secure.
- Use an install without accounts only on your own computer, never behind a proxy.
- One install serves one company. Do not put two companies in one.
- Deleting data after `keep_data_days` removes values and history. A list of exported document numbers stays, so that a duplicate is still recognised.
- `claude_code` as a model provider is for development only.
