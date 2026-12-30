// The free address: a Worker at NAME.ACCOUNT.workers.dev that hands every request to IntakeFlow through the tunnel.
// It keeps nothing and decides nothing. Sign-in and all checks are IntakeFlow's own.
const DOWN = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>IntakeFlow is not answering</title><style>body{font:16px/1.5 system-ui;max-width:32rem;margin:20vh auto;padding:0 1rem}</style>
<h1>IntakeFlow is not answering</h1><p>It may be restarting, which takes a minute or two. Documents already added are safe.</p>
<p><a href="/">Try again</a></p></html>`;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    // Never send a password or a session over an open line.
    if (url.protocol === "http:" && !env.LOCAL_TEST) {
      url.protocol = "https:";
      return Response.redirect(url.href, 308);
    }
    // Inside the tunnel it is plain http. The host stays as the visitor wrote it, which IntakeFlow compares.
    url.protocol = "http:";
    // "manual": a redirect, such as the one to Google, belongs to the browser and is not followed here.
    const inner = new Request(url, new Request(request, { redirect: "manual" }));
    inner.headers.set("x-forwarded-proto", "https");
    try {
      return await env.APP.fetch(inner);
    } catch (e) {
      console.error("no answer through the tunnel:", String(e));
      return new Response(DOWN, {
        status: 503,
        headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", "retry-after": "60" },
      });
    }
  },
};
