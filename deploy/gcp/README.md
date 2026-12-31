# IntakeFlow on Google Cloud, behind Cloudflare

One small machine in a Google Cloud project of its own, reached only through a Cloudflare Tunnel, at an address such as `intake.example.com`, or without a domain at a free `intakeflow.YOUR-ACCOUNT.workers.dev`.

```
 browser ──► Cloudflare (https) ◄── tunnel, opened from inside ──  one machine at Google
                                                                  ├ IntakeFlow (container, no rights), sign-in with Google
                                                                  ├ data disk, copied every day
                                                                  └ keys from Secret Manager ──► Claude
```

The machine accepts no connection from the internet: the tunnel is opened from the inside, and no firewall rule lets anything in except Google's own
maintenance gate. People sign in with Google, and only the addresses in `ALLOWED_EMAILS` get in.

`hosting.sh` does the Google part. It shows its plan before it changes anything, can be run again at any time, and only ever touches the project it made.

## What it costs

List prices of December 2026, a month of running all the time, before tax.

| | Free-allowance region (`us-central1-a`, `e2-micro`) | Mumbai (`asia-south1-a`, `e2-small`) |
|---|---|---|
| Machine | 0, within the monthly free allowance of the billing account | about $14.70 |
| Outgoing address | about $3.65 | about $3.65 |
| Disks, copies, images, builds, keys | cents | about $1 |
| **Together** | **about $4 (₹340)** | **about $19 (₹1,800)** |

The address, the tunnel and the Google sign-in cost nothing. **Reading documents costs extra** and is billed by Anthropic to your key, or by Google with `PROVIDER=vertex`:
roughly $0.05 for a simple page and $0.22 for a four-page document when the large model reads everything. The preset `READING=economy` lets small models read first and
saved 30 to 40 % in [our measurements](../../docs/COST.md). `DAILY_LIMIT_USD` stops reading for the day at that estimated amount. The budget alert at Google sends mail; it does not stop anything.

The free allowance is one per billing account. If another project already uses it, the small machine costs about $7.

`e2-micro` has 1 GB of memory. IntakeFlow needs about 130 MB, and the image is built without the parts that need more:
marks on *scanned* pages, the learning word reader, Postgres, SFTP and Microsoft 365. Scans are read all the same. To add parts, use a machine with 4 GB and set `_EXTRAS` in `cloudbuild.yaml`.

## Set it up

You need the [gcloud command](https://cloud.google.com/sdk/docs/install), signed in; a Cloudflare account, with a domain or [without one](#without-a-domain); and a key from the [Anthropic Console](https://console.anthropic.com/) with some credit.

**1. Settings.**

```bash
cd deploy/gcp
cp settings.env.example settings.env      # fill it in; `gcloud billing accounts list` shows the billing account
./hosting.sh plan                         # every change it would make, and changes nothing
```

**2. The project and the empty safe for the keys.**

```bash
./hosting.sh up                           # stops where the keys are needed
```

**3. Sign-in with Google**, in the [Google Cloud console](https://console.cloud.google.com/auth/overview) with the new project chosen. Google offers no command for this.

1. *Google Auth Platform → Get started*: a name, your address, audience *External*.
2. *Audience → Test users*: add the addresses that may sign in. Leave the app in testing: then Google itself turns everybody else away as well.
3. *Clients → Create client → Web application*. Under *Authorised redirect URIs* enter `https://YOUR-HOSTNAME/auth/callback`.
4. Put the client id into `settings.env` as `GOOGLE_CLIENT_ID`. Keep the client secret at hand for step 5; Google shows it once.

**4. Cloudflare.** This is for a domain of yours. If you have none, do [this](#without-a-domain) instead.

1. *Networking → Tunnels → Create Tunnel*, name `intakeflow`. Under *Setup Environment* the command shown contains a long text that starts with `eyJ`: the token for step 5. Do not run the command. Later the token is in the tunnel's *Overview*, on the card *Tunnel token*.
2. In the tunnel, *Routes → Add route → Published application*: the address from `HOSTNAME`, service URL `http://app:8080`. This also makes the subdomain.

**5. The keys.** Run this yourself. What you type stays hidden and goes straight to Google's Secret Manager, not into a file.

```bash
./hosting.sh secrets
./hosting.sh up                           # builds the image and starts the machine: about ten minutes
```

**6. Open your address** and press *Sign in with Google*.

To let in someone else, add the address in both places, `ALLOWED_EMAILS` and the test users, and run `./hosting.sh settings`. To shut someone out, remove it there and turn off the
account under *Settings → People*, which ends an open session at once.

If you want a second door in front, Cloudflare Access can ask for a code by mail before anyone reaches IntakeFlow (*Zero Trust → Access controls → Applications*, free up to 50 people).
Without Google, set `SIGN_IN=password`: IntakeFlow then has accounts of its own, and `./hosting.sh password` shows the first one.

## Without a domain

Cloudflare gives every account a free name under `workers.dev`. A small Worker there, [`address/worker.js`](address/worker.js), hands each request to IntakeFlow through the same tunnel.
It stores nothing, and sign-in stays with IntakeFlow. This takes the place of step 4 and needs [Node.js](https://nodejs.org/):

```bash
cd address
npx wrangler@4 login
npx wrangler@4 tunnel create intakeflow   # shows the tunnel's id
npx wrangler@4 vpc service create intakeflow --type http --tunnel-id THE-TUNNEL-ID --hostname app.intakeflow.internal --http-port 8080
# put the service id it shows into wrangler.jsonc, then:
npx wrangler@4 deploy                     # shows the address
```

Put the address without `https://` into `settings.env` as `HOSTNAME` and use it in step 3. The token for step 5 is in the Cloudflare dashboard: *Networking → Tunnels → intakeflow → Overview → Tunnel token*.
The tunnel needs no route.

What to know about it:

- The connection from the Worker to the tunnel is Cloudflare's [Workers VPC](https://developers.cloudflare.com/workers-vpc/), a beta. It is free on every plan during the beta; the price afterwards is not published.
- The free plan passes 100,000 requests a day and files up to 100 MB in one upload.
- Cloudflare advises against `workers.dev` for business-critical sites. For customers, use a domain: do step 4, change `HOSTNAME` and the redirect address at Google, and run `./hosting.sh settings`.

## Day to day

| | |
|---|---|
| `./hosting.sh status` | Is it running, how full is the disk |
| `./hosting.sh selftest` | Try everything with three sample documents in a copy beside the real site: sign-in, instructions, reading, feedback, approval, dashboard. The copy is deleted afterwards. A few cents of your key |
| `./hosting.sh tab "Name" bill_of_lading` | Add a tab for a client to the sidebar. An administrator can do the same in the browser. Client names stay on the machine, never in this repository |
| `./hosting.sh logs`, `logs -f` | What it is doing |
| `./hosting.sh update` | Build what is committed here and switch to it. Under a minute of pause; documents in the queue wait |
| `./hosting.sh update TAG` | Back to an earlier image. The last three are kept |
| `./hosting.sh settings` | After a change in `settings.env`: who may in, limit, company name, time zone, address |
| `./hosting.sh config-get`, `config-put` | Change fields, checks and outputs in `config.yaml`. A file with a mistake is refused and nothing changes |
| `./hosting.sh secrets` | Change a key. Then `restart`. Delete the old key at Anthropic or Cloudflare |
| `./hosting.sh snapshots` | The daily copies of the last seven days |
| `./hosting.sh remove` | Delete the project with everything in it. Asks for its name |

The company context and the field rules are not in these files. They are written in the browser, under *Instructions*.

The system updates itself and restarts on Sundays at 22:00 UTC, a pause of a minute or two.

## Bring back a copy

```bash
P="--project YOUR_PROJECT --zone us-central1-a"
gcloud compute instances stop intakeflow $P
gcloud compute instances detach-disk intakeflow --disk intakeflow-data $P
gcloud compute disks create intakeflow-data-restored --source-snapshot NAME --type pd-standard $P
gcloud compute instances attach-disk intakeflow --disk intakeflow-data-restored --device-name intakeflow-data $P
gcloud compute instances start intakeflow $P
```

The old disk stays until you delete it. Everything added since the copy is only on the old disk.

## If something is wrong

| What you see | Why, and what to do |
|---|---|
| Cloudflare error 1033 | The tunnel is not connected. `./hosting.sh logs`: a wrong token shows there. A new machine needs about five minutes |
| "IntakeFlow is not answering" at `workers.dev` | The Worker runs and the tunnel or the machine does not. `status`, then `logs`. The tunnel must connect by QUIC (outgoing UDP 7844), which the log names |
| Cloudflare error 502 | The tunnel works, IntakeFlow does not answer. Is the service URL exactly `http://app:8080`? Then `logs` |
| Google says "access blocked" | The address is not among the test users of step 3 |
| Google says "redirect_uri_mismatch" | The redirect address of step 3 is not exactly `https://YOUR-HOSTNAME/auth/callback` |
| "… is not allowed to use this app" | The address is not in `ALLOWED_EMAILS` |
| "the secret … has no value yet" in the log | `./hosting.sh secrets`, then `restart` |
| New documents wait and the page speaks of the daily limit | `DAILY_LIMIT_USD` is reached. Raise it and run `settings`, or wait until midnight in `TIMEZONE` |
| Readings fail with a credit message | The prepaid credit at Anthropic is used up |
| `update` says there is nothing new | Only committed changes are built. Commit first |

## What was tested, and what was not

`tests/test_hosting.py` runs every command against a stand-in for Google Cloud, and the start of the machine against a stand-in for its metadata and Secret Manager.
Beyond that, the plan was checked by the real `gcloud` for its options, the scripts ran with the bash 3.2 of macOS, and disk, image, sign-in and tunnel program were started in real containers.
The project, budget, secrets, network and image store were made in a real Google Cloud project on 30 December 2026.
The Worker of the free address is tested in Cloudflare's own runtime, also in front of a real IntakeFlow (`cd address && npm ci && npm test`; `INTAKEFLOW_URL` names a running one).
The machine, the tunnel, the free address and reading with a real key ran on 31 December 2026 (`./hosting.sh selftest`).
**Not yet confirmed: a person signing in with Google from start to end.** The way to Google's page and the address it returns to were checked.
