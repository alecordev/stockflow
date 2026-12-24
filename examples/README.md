# Examples

| Model | Shows |
|---|---|
| `savings.toml` | Smallest useful model, TOML, scenario |
| `falling-rock.json` | JSON, adaptive `rk45` integration |
| `predator-prey.yaml` | Oscillation, phase chart, sensitivity, optimisation |
| `epidemic.yaml` | Policies, stacked chart, calibration to (synthetic) data |
| `product-adoption.yaml` | S-shaped growth, reinforcing and balancing loops |
| `carrying-capacity.yaml` | Lookups, overshoot and collapse, non-negative stock |
| `supply-chain.yaml` | Material delay, smoothing, oscillation from management policy |
| `drug-dosage.yaml` | Pulse trains, thresholds, variation between patients |
| `standards-war.yaml` | Noise and path dependence |
| `regional-migration.yaml` | Arrays, flows between regions, map |
| `lake-chain.yaml` | Modules: one template used three times |
| `contagion-network.yaml` | Agents in a network, connected to a stock |
| `clinic.yaml` | Queues and resources, connected to a stock |
| `share-price.yaml` | Stochastic differential equations |
| `autocatalysis.yaml` | Stiff equations, implicit method |
| `outbreak-response.yaml` | Dates, an adaptive rule, Bayesian calibration, forecast check, scenario discovery, value of information, saved dashboard |
| `shallow-lake.yaml` | Tipping points: two stable states and no easy way back |

`epidemic.yaml` also has a Bayesian calibration, a policy search and model tests.

```sh
uv run stockflow run examples/predator-prey.yaml
uv run stockflow sensitivity examples/predator-prey.yaml ecology
uv run stockflow optimize examples/epidemic.yaml calibrate
```

## Sources

| Model | Source |
|---|---|
| `product-adoption.yaml` | F. M. Bass (1969); first and repeat purchases as in J. D. Sterman, *Business Dynamics* (2000), chapter 9 |
| `supply-chain.yaml` | Structure as in *Business Dynamics*, chapter 18 |
| `predator-prey.yaml` | A. J. Lotka (1925), V. Volterra (1926); numbers from an unsigned teaching model |
| `drug-dosage.yaml` | Standard one-compartment model; several numbers from an unsigned teaching model |

The files are written for Stockflow and are under its [licence](../LICENSE). If you know the author of an unsigned
model, or miss a credit, please open an issue.

Parameter values are illustrative. They are not estimates for real decisions, medical ones included.
