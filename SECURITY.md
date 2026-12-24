# Security

## Report a problem

Please report vulnerabilities privately: open the **Security** tab of the repository on GitHub and choose **Report a
vulnerability**. Do not open a public issue. Describe the version, the steps and what an attacker gains. We are a small
project without guaranteed response times, and we credit reporters who wish it.

Only the latest version gets fixes.

## What to know before you run Stockflow

- **There is no login.** Everybody who reaches the platform can read, change and delete every model, run and story.
  Compose therefore publishes its ports on `127.0.0.1` only. Before exposing it, put it behind a proxy that authenticates
  users and terminates TLS.
- **Redis has no password** and must not be published. Whoever writes to it can give work to the workers.
- **Flower** shows the queue without a login; set `FLOWER_BASIC_AUTH` before exposing it.
- **Exported pages contain the whole model.**

## What we consider a vulnerability

- Model text, an imported file or a story that executes code, reads files or reaches the network.
- Text of a model or story that runs scripts in the browser of a reader.
- Another website that reads or changes anything through the browser of a user.
- A request that gets past the documented limits and stops the service.

That a visitor without a login can change data is known and documented above, so it is not one.

The design behind this: [Safety](packages/engine/docs/architecture.md#safety) and the [runbook](RUNBOOK.md#security).
