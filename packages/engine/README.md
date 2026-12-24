# Stockflow engine

System-dynamics models from YAML, TOML or JSON: solver, scenarios, sensitivity, optimisation, charts
and a Vensim converter. The format is described in [docs/model-format.md](../../docs/model-format.md).

## Command line

```sh
stockflow run model.yaml --scenario base --set birth_rate=0.2 --out results
stockflow sensitivity model.yaml [name]      # Monte Carlo defined in the model
stockflow optimize model.yaml [name]         # one goal, or fit to data
stockflow calibrate model.yaml [name]        # Bayesian: ranges of parameters
stockflow policy model.yaml [name]           # trade-offs between several goals
stockflow forecast model.yaml [name]         # would the model have predicted its data?
stockflow discover model.yaml [name]         # conditions that lead to an outcome
stockflow information model.yaml [name]      # what is worth knowing before choosing
stockflow tipping model.yaml CONSTANT 0 1    # values at which the behaviour changes
stockflow import-data model.yaml table.csv --time week --series cases=reported   # CSV or Excel
stockflow test model.yaml                    # tests of the model and automatic ones
stockflow loops model.yaml                   # which feedback loop dominates when
stockflow document results -f pdf            # report of a run as PDF or Word (docx)
stockflow equations model.yaml               # as text or LaTeX
stockflow equilibria model.yaml              # steady states and their stability
stockflow export model.yaml TARGET           # latex, html, javascript, python, julia, matlab, r
stockflow import-latex file.tex              # equations to a model
stockflow flatten model.yaml                 # modules written out
stockflow validate model.yaml                # structure and units
stockflow graph model.yaml                   # feedback loops
stockflow convert model.mdl -o model.yaml    # from Vensim, or between formats
stockflow schema > model.schema.json         # completion in editors
```

`run` and the analyses that save results write `data.csv`, Parquet tables, `result.json`, PNG charts
(`--engine matplotlib|seaborn`, `--theme light|dark`) and an interactive Plotly `report.html`.

## Python

```python
import stockflow as sf

model = sf.compile_model(sf.load("examples/predator-prey.yaml"))
result = sf.run(model, {"predation_rate": 0.02})
result.frame  # pandas DataFrame indexed by time
sf.run_scenarios(model)  # base and every scenario
sf.run_sensitivity(model, model.model.sensitivity["ecology"]).bands["prey"]
```

Design: [docs/architecture.md](docs/architecture.md). What the analyses compute and how to read them:
[docs/methods.md](docs/methods.md). Tests: `uv run pytest packages/engine -n auto`.
