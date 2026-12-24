# Engine design

| Module | Job |
|---|---|
| `schema`, `loader`, `patch` | Document structure; reading and writing YAML, TOML, JSON; edits that keep comments |
| `expressions` | Equation language: whitelist, array expansion, code writer |
| `modules`, `dates` | Expands templates; turns `clinic.queue` into `clinic_queue`, rules into variables, dates into numbers |
| `compiler` | Checks, hidden stocks, dependency order, generated Python |
| `native`, `kernels` | The same equations as LLVM code; the time loop compiled by Numba |
| `hybrid_native`, `hybrid_kernels` | Agents and discrete events as machine code |
| `sparse` | Pattern, colouring and sparse factorisation for the implicit method |
| `runtime`, `integrate` | Functions used by generated Python; integration methods |
| `hybrid` | Agents and discrete events, which exchange values with the stocks once per step |
| `simulate`, `analysis` | Runs, scenarios, batches; sensitivity (Monte Carlo, Sobol) and optimisation |
| `decisions` | Bayesian calibration, policy search, model tests |
| `forecast`, `discovery`, `information` | Forecast checks, scenario discovery, value of information |
| `continuation` | Tipping points: steady states and oscillations while one constant changes |
| `tables` | Measurements from CSV and Excel |
| `standalone`, `assets` | Pages with sliders and stories that need no server |
| `symbolic`, `exporters`, `dominance` | LaTeX, equilibria, LaTeX import; programs in other languages; loop scores and causes |
| `results`, `charts`, `report` | Tables and metadata; static and interactive output |
| `documents` | Reports as PDF and Word through Pandoc and XeLaTeX |
| `graph`, `units`, `vensim` | Causal structure; dimension checks; `.mdl` converter |

## From document to numbers

1. **Structure.** Pydantic checks types and ranges. The compiler then checks names, arguments,
   references and dimensions, and reports problems together with their paths.
2. **Modules** are expanded, then **arrays** become scalars such as `pop[north]`. A sum over 8 or more
   elements gets a hidden node that all its users share, so 400 regions with a common total are cheap.
3. **Functions with memory** become hidden nodes whose ids start with `#`: `smooth3` is three stocks.
4. **Order.** One topological sort for running and one for the initial time, where stocks depend on
   their initial expression. Quantities that never change are computed once.
5. **Python program.** One function returns the derivatives. Each variable sits on its own line, so
   a numeric error is traced from line number to variable name.
6. **Machine code**, when it pays: batches always, single runs when Python would need clearly longer than
   compiling. LLVM compiles a small model in about 10 ms, Numba would need a second. Numba compiles only
   the time loop, once per machine, and keeps it on disk (`NUMBA_CACHE_DIR`).

## Python and machine code

Both give the same numbers: bit for bit with `euler`, `heun` and `rk4` in all examples, to about 1e-13 with
the adaptive methods. `test_native.py` compares every function. Python raises errors where arithmetic on
the processor yields infinity or hides it (`min(1 / 0, 1)`), so the machine code sets a flag there. A
single run with that flag is repeated in Python, which names the variable. In batches such runs continue
and count as failed when a result is not finite.

Runs of a batch are divided among threads (`STOCKFLOW_THREADS`, at most 8 by default); LLVM code does not hold
Python's lock. In a model with agents or processes, run `i` of a batch is `run(seed + i)`, whatever the number of threads.

**Agents and processes** have machine code too, in the same loop as the stocks. It draws the same random numbers in the
same order as Python, so the choice of version changes only the speed. Python remains for models with more than 8
groups, chained comparisons with `random`, more than 20 million noise numbers in a run, and very large bursts of
arrivals. Short runs use Python until the loop is loaded, so they never wait for the compiler.

## Implicit method

`stiff` is SDIRK4 of Hairer and Wanner (order 4, L-stable, error estimate of order 3) with a simplified
Newton iteration. The Jacobian comes from finite differences and is reused while Newton converges
quickly. Stocks that no flow has in common are shifted together, so a chain of 1,600 stocks needs a handful of
evaluations. From 24 stocks on, a sparse factorisation is used when it is less work. It does not exchange rows; each one
is tested, and a full factorisation with pivoting replaces a bad one. A trial value outside the domain of a function shortens the step and is not an error.

## Rules within a step

`t` is the current stage time. `th` is the start of the step plus half a step: test inputs compare
with it, so rounding cannot shift a switch and Runge-Kutta stages see one value. Noise,
`delay_fixed` and samples held by `sample_if_true` change only between steps. `rk45` takes adaptive
steps inside each model step; a trial step that leaves the domain of a function is repeated with a shorter one.

`time` itself and data series are read at the stage time. A condition such as `time >= 3`, and data with `mode: hold`,
can therefore switch inside a step, and `heun` and the Runge-Kutta methods then mix both values in that one step: an
error of up to half a step of the flow. `euler` has none, and `step()` and `pulse()` are exact with every method.

## Safety

Model text is never executed. `ast.parse` builds a tree, `_check` accepts listed node types only, and
`Emitter` writes new code in which every variable name is generated (`v12`) and every literal is a
float. The program runs without builtins. When extending the language, extend `_check` first and add
rejected forms to `test_unsafe_or_unsupported_syntax_is_rejected`.

## Add a function

1. Add its name and argument count to `FUNCTIONS` (or `STATEFUL`) in `expressions.py`.
2. Implement it in `SCALAR` and `VECTOR` in `runtime.py` and in `native.py`, or in `_Builder.stateful`.
3. Give its unit rule in `units.py` and its Vensim name in `vensim.py`.
4. Add it to `CASES` in `test_native.py`, test its values, and add it to `docs/model-format.md`.

## Limits

2,000,000 steps, 20,000 scalar variables (100,000 with the hidden ones of functions with memory), 2,000,000 parts of
expanded equations, 180 levels in one equation, 50,000,000 saved values for all scenarios of a run, 20,000 sensitivity
runs. `tests/test_hostile.py` holds small inputs that would get past a limit counted too late. There is no solver for simultaneous equations. The implicit method slows down with the cube of the number of stocks when every
flow depends on all of them, for example through a total.
