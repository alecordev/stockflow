# Vensim comparison

## Concepts

| Vensim | Stockflow |
|---|---|
| Level, `INTEG` | `stocks` with `inflows`/`outflows` or `net_flow` |
| Rate, auxiliary, constant | `flows`, `auxiliaries`, `constants` |
| Lookup, `WITH LOOKUP` | `lookups` |
| Data variable | `data` |
| Subscript range | `dimensions` |
| `.cin` changes files | `scenarios`, or overrides at run time |
| Sensitivity simulation | `sensitivity` |
| Optimisation and calibration | `optimization`, `calibration` (Bayesian), `policies` |
| Units check | `stockflow validate` |
| Causes and uses trees, loops | `stockflow graph`, and the diagram in the browser |
| SyntheSim | *Live*: charts follow the sliders |
| Gaming mode | *Play*: decide, advance, decide again |
| Reality Check | `tests` in the model, and automatic ones (simpler) |
| Euler, RK4 | `euler`, `heun`, `rk4`, `rk45`, `stiff` |

Not available: macros (use [modules](model-format.md#modules)), Kalman filtering, Venapps, `ALLOCATE`, vector
functions, `FIND ZERO` and simultaneous equations.

## Conversion

`stockflow convert model.mdl` reads text models (`.mdl`; save binary `.vmf` files as text first).
Names become lowercase identifiers and the original name is kept as a label. An equation that
cannot be converted becomes a constant 0 with a warning: read the warnings. Typical causes are
equations never written (`A FUNCTION OF`), external files (`GET XLS DATA`), and arrays defined in
several parts, of which only the first is used. Vensim's Auto integration becomes fixed-step `rk4`.

## Deliberate differences

- **Noise:** the generator differs, so random models agree in distribution, not value by value. Each
  noise function has its own stream derived from the model seed; seeds in the equations are ignored.
  `random_normal` clips at its limits, where Vensim draws again.
- **Test inputs** (`step`, `pulse`, ...) hold their value within a step, so a pulse delivers its exact
  area with every integration method.
- **Division by zero** stops the run and names the variable and time.

## Verification

The engine is tested against closed-form solutions: convergence order of each method, conservation
in delays, trend and calibration recovery. It has not been compared with Vensim itself.

It was compared with [PySD](https://github.com/SDXorg/pysd), an independent translator, on 88
distinct Vensim models from textbooks and course work (December 2026, Euler, relative tolerance 1e-6
on every shared variable):

| Outcome | Models |
|---|---|
| Match | 69 |
| Differ: random numbers drive the model | 10 |
| Differ by 0.01%: PySD truncates the first target of `SMOOTH3I` to an integer when the initial value is one; a hand calculation agrees with Stockflow | 1 |
| Not run by PySD | 7 |
| Not run by Stockflow: circular initial values | 1 |

Of the 88, 87 convert and run; some of those needed equations replaced, with warnings. Repeat with
`uv run --with pysd python scripts/crosscheck_pysd.py <folder>`. The original models are not
distributed here because many are copyrighted. Some files in `examples/` describe the same well-known systems; their
[sources](../examples/README.md#sources) are named.

Vensim is a trademark of Ventana Systems. Stockflow is an independent project.
