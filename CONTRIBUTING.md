# Contributing

Thank you for helping. Bug reports, models, documentation and code are all welcome.
Please follow the [code of conduct](CODE_OF_CONDUCT.md), and report security problems [privately](SECURITY.md).

## Report a bug or propose something

Open an issue. For a wrong number or an error, add the smallest model that shows it, the command or steps, what you
expected and why (a formula, a hand calculation, another program), and the output of `stockflow --version`.
For larger changes, ask in an issue before you write code. [Decisions](docs/decisions.md) says what was
considered and what is out of scope.

## Set up

You need [uv](https://docs.astral.sh/uv/), which also installs Python 3.13, and Node 22 or later for the frontend.

```sh
uv sync
uv run stockflow run examples/epidemic.yaml
cd apps/frontend && npm ci && npm run dev       # `npm run mock` gives an API without a backend
```

## Make a change

1. Read the parts of the [engineering guide](AGENTS.md) that concern it: where things go, the rules, and lessons learned.
2. Add a test that fails without your change. Numbers are tested against a formula or a hand calculation.
3. Change the documentation in the same pull request, and add a line to the [changelog](CHANGELOG.md).
4. Run the checks listed under [Commands](AGENTS.md#commands). Nothing runs on GitHub: say in the
   pull request which ones you ran.
5. In the pull request say what changes, why, and what you did not check.

Tools that write code are fine. You answer for what you submit, as if you had written every line.

## Models and data

Contribute only what you may publish. Name the source of equations and numbers in a comment at the top of the model,
mark invented data as synthetic, and do not add models of others, such as `.mdl` files from textbooks.

## Licence

Contributions are accepted under the [Apache License 2.0](LICENSE), as section 5 of the licence says. You keep your
copyright, and there is nothing to sign.
