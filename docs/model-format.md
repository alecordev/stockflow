# Stockflow model format (version 1)

A model is one document in **YAML, TOML or JSON**; all three share the same structure.
Names are identifiers (`[A-Za-z_][A-Za-z0-9_]*`), must be unique across sections, and
display as their `label` (default: the name with underscores as spaces).

```yaml
version: 1
name: predator-prey            # slug: lowercase letters, digits, dashes
title: Predator-Prey
description: Lotka-Volterra population cycles.
tags: [ecology, oscillation]

time:
  start: 0
  stop: 12
  step: 0.03125                # integration step
  save_step: 0.125             # optional, a multiple of step (default: step)
  unit: month
  origin: 2020-03-01           # optional calendar date at time 0; results then show dates
  method: rk4                  # euler | heun | rk4 | rk45 (adaptive) | stiff (implicit, adaptive)
seed: 1                        # optional noise seed

constants:
  prey_birth_fraction: 1                                  # shorthand
  predation: {value: 0.035, unit: 1/month, doc: Encounter rate, range: [0, 0.05, 0.001]}

stocks:
  prey: {initial: 100, inflows: [prey_births], outflows: [prey_deaths], unit: animal}
  # `initial` may be an expression. `net_flow: <expression>` replaces inflows/outflows.
  # `non_negative: true` limits outflows so the stock never drops below zero.
  # `noise: <expression>` adds a random disturbance; see Random processes.

flows:
  prey_births: prey_birth_fraction * prey                 # shorthand
  prey_deaths: {equation: predation * prey, unit: animal/month}

auxiliaries:
  crowding: {equation: crowding_table(prey / 100)}

lookups:                       # table functions, called like functions
  crowding_table: {points: [[0, 0], [1, 1], [2, 1.5]], mode: linear}  # linear | hold | extrapolate

data:                          # exogenous time series, used as plain variables
  observed: {times: [0, 6, 12], values: [100, 40, 90], mode: linear}

scenarios:                     # named sets of constant overrides ("base" always exists)
  fertile: {title: Fertile prey, set: {prey_birth_fraction: 1.5}}

charts:
  - {title: Populations, kind: line, y: [prey]}           # line | area | stacked | phase
  - {title: Phase, kind: phase, x: prey, y: [prey_births]}

sensitivity:                   # what uncertain constants do to the results
  birth:
    method: monte_carlo        # monte_carlo | sobol (share of the variance due to each parameter)
    runs: 200
    sampling: latin_hypercube  # latin_hypercube | random
    seed: 1
    parameters:
      prey_birth_fraction: {distribution: uniform, min: 0.5, max: 1.5}
      # normal {mean, sd, min?, max?} | lognormal {mean, sd} (of the log) | triangular {min, mode, max}
    outputs: [prey]

optimization:                  # policy optimisation and calibration
  most_prey:
    goal: maximize             # maximize | minimize | fit
    variable: prey
    reduce: mean               # final | mean | min | max | integral (ignored by fit)
    parameters: {predation: [0.01, 0.05]}
    max_evaluations: 300
    # goal: fit  ->  data: observed   (a `data` series; minimises the root mean square error)

calibration:                   # Bayesian: ranges of parameters that agree with the data
  posterior:
    observations: [{variable: prey, data: observed, error: normal}]   # normal | lognormal; sd: optional
    parameters: {predation: {min: 0.01, max: 0.08}}                   # priors: as in sensitivity
    samples: 4000

policies:                      # several goals at once; the result is the set of best compromises
  coexist:
    objectives:                # 1 to 4
      - {variable: prey, goal: maximize, reduce: mean}
      - {variable: prey, goal: maximize, reduce: min}
    constraints: [{variable: prey, reduce: min, min: 5}]
    parameters: {predation: [0.01, 0.05]}
    uncertain: {prey_birth_fraction: {min: 0.8, max: 1.2}}            # optional: judge over futures
    futures: 50
    measure: worst             # mean | worst | p10
    population: 40
    generations: 40

tests:                         # must hold at every saved time
  never_negative: prey >= 0                                           # shorthand
  no_predators: {title: Prey grow alone, set: {predation: 0}, check: prey >= 100, from: 1, to: 5}

forecasts:                     # would the model have predicted the data?
  check:
    calibration: posterior     # its data, parameters and priors
    cutoffs: [6, 9]            # use the data up to here, predict the rest; numbers or dates
    horizon: 3                 # optional; default: to the end of the run

discovery:                     # which conditions lead to an outcome
  collapse:
    outcome: {variable: prey, reduce: min, max: 5}                    # min, max or both
    parameters: {prey_birth_fraction: {min: 0.5, max: 1.5}}           # distributions as above
    set: {predation: 0.03}     # optional: the policy under test
    runs: 1000

information:                   # what is it worth to know a constant before choosing?
  survey:
    options: [base, fertile]   # scenarios to choose from; they may not set an uncertain constant
    objective: {variable: prey, goal: maximize, reduce: mean}
    uncertain: {predation: {min: 0.02, max: 0.05}}
    runs: 2000

dashboards:                    # what the play page shows
  overview: {title: Overview, charts: ["0", prey], numbers: [prey], decisions: [predation], every: 1}
  # charts: variables, or positions in the list of charts ("0" is the first)

layout:                        # optional diagram positions (centre of each symbol)
  prey: [540, 100]
```

## Arrays (Vensim subscripts)

```yaml
dimensions: {region: [north, south]}
constants:
  growth: {dims: [region], value: {north: 0.02, south: 0.03}}   # scalar, list or mapping
stocks:
  pop: {dims: [region], initial: 100, inflows: [births]}
flows:
  births: {dims: [region], equation: "growth[region] * pop[region]"}
auxiliaries:
  total: sum(pop[:])
```

Inside an equation use a dimension name (`pop[region]`), an element (`pop[north]`), or `:`
inside `sum`, `prod`, `vmin`, `vmax`. Results are named `pop[north]`.

A dimension may index an array of another one that has all its elements. That describes flows between places:

```yaml
dimensions: {region: [north, south], destination: [north, south]}
auxiliaries:
  moves: {dims: [region, destination], equation: "leaving[region] * attraction[destination] / sum(attraction[:])"}
```

## Dates

With `time.origin`, the date at time 0, and a `unit` of `second`, `minute`, `hour`, `day`, `week`, `month`,
`quarter` or `year`, results show dates. The model still counts in numbers. Dates may also be written in
`data.<name>.times`, in `cutoffs`, and as `date(2020, 4, 15)` in equations. Months, quarters and years follow the
calendar, so time 1.5 in months is half-way through the second month.

```yaml
time: {origin: 2020-03-01, stop: 120, unit: day}
data: {cases: {times: [2020-03-05, 2020-03-12], values: [10, 48]}}
auxiliaries: {closed: "1 if time >= date(2020, 3, 20) else 0"}
```

## Rules

An adaptive policy: while a rule is active, some constants have other values.

```yaml
constants: {contacts: 10, trigger: 500, release: 100}
rules:
  distancing:
    when: infected > trigger       # switches the rule on
    until: infected < release      # switches it off; default: when `when` no longer holds
    at_least: 14                   # optional: shortest time it stays on
    set: {contacts: 4}             # constants without dimensions; the value may be an expression
```

Conditions are looked at once per step and act from the next one, whatever the method. At the start no rule is
active. If two active rules set the same constant, the later one in the file wins. Equations use the value in
force; `contacts` in results is still the constant, `contacts_in_force` the value that acted, and
`distancing.active` is 0 or 1. The thresholds are ordinary constants, so a policy search can choose them.

## Maps

```yaml
maps:
  spread:
    title: Infected by region
    dimension: region
    places: {north: [-3.7, 40.4], south: [-6.0, 37.4]}   # longitude, latitude
    coordinates: geographic        # geographic | plane (any x, y; y grows upwards)
    shapes: {north: [[[-4, 40], [-3, 40], [-3, 41]]]}    # optional outlines: lists of rings
    color: infected                # variable with dims [region]
    size: population               # optional, the same: area of a circle
    flows: travel                  # optional: dims [from, to] whose elements all have places
```

## Modules

A template is a part that can be used several times. Inside it, names are local.

```yaml
templates:
  tank:
    inputs: [supply]                                  # every use must give these
    constants: {drain_time: 5}
    stocks: {water: {initial: 10, inflows: [filling], outflows: [draining]}}
    flows: {filling: supply, draining: water / drain_time}
modules:
  upper: {use: tank, inputs: {supply: rain}, set: {drain_time: 8}}
  lower: {use: tank, inputs: {supply: upper.draining}}
constants: {rain: 2}
```

`upper.water` in an equation, a chart or any other place means the variable whose id is `upper_water`.
Results and API use the id. Templates cannot contain modules. They may use names of the main model.

## Agents

Individuals simulated one by one, next to the stocks. In each time step they first report, then the
stocks move, then the agents move with the values of the start of the step.

```yaml
agents:
  person:
    count: 1000
    attributes:
      age: {initial: "random_uniform(0, 80)", rate: 1/365}            # or next: <value after the step>
    states: [susceptible, infected, recovered]
    initial_state: {susceptible: 0.99, infected: 0.01}                # or one name
    transitions:
      - {from: susceptible, to: infected, rate: infectivity * neighbors_infected}
      - {from: infected, to: recovered, after: "random_exponential(8)"}
    network: {kind: small_world, degree: 8, rewiring: 0.1}            # random | small_world | scale_free
    # without a network: arrivals: <agents per time>, departures: <rate per agent>
```

A transition has one of `rate` (probability per time), `when` (condition) or `after` (time in the
state, drawn on entry), and optionally `set: {attribute: value}`. Expressions of agents can use every
variable of the model, their own attributes, `index` (0, 1, ...), `time_in_state`, `in_<state>` (0 or
1), and with a network `neighbors` and `neighbors_<state>` (numbers). Random functions draw once per
agent and step.

An agent changes state at most once per step, so choose `step` well below the time spent in a state.
`when` goes before the others; among several `rate`s the moves are shared in proportion. The shares in
`initial_state` must add up to 1. Without it all agents start in the first state. `set` uses the values
of the start of the step. An agent's own names hide variables of the model with the same name.

Equations can use `person.count`, `person.<state>`, `person.mean_<attribute>`,
`person.total_<attribute>` and `person.<from>_to_<to>` (transitions per time in the last step).

## Discrete events

Customers arrive at random moments, wait for resources and are served, exactly in time and not in
steps.

```yaml
processes:
  clinic:
    arrivals: patients_per_hour                       # may be any expression
    resources: {nurse: 2, doctor: doctors_on_duty}    # units; may change during the run
    stages:
      - {name: triage, resource: nurse, duration: "random_exponential(0.1)"}
      - {name: visit, resource: doctor, duration: 0.3, patience: 2, next: {exit: 0.8, lab: 0.2}}
      - {name: lab, duration: 1, next: {visit: 1}}
```

`initial: <number>` puts customers in the first queue at the start. Stages that share a resource share one
queue, first come, first served; if the first needs more units than are free, those behind wait too. `patience` is the longest wait before leaving. Shares in `next`
are scaled to add up to 1. Rates and resources keep the value of the start of a step.

Equations can use `clinic.arrived`, `clinic.completed`, `clinic.abandoned` (totals),
`clinic.in_system`, `clinic.mean_duration`, for each stage `clinic.visit_queue`, `clinic.visit_busy`
and `clinic.visit_wait` (mean of all waits that ended, also zero and abandoned ones), and for each resource
`clinic.doctor_use` (0 to 1, at that moment).

## Random processes

`noise` on a stock makes it a stochastic differential equation, `dx = flows dt + noise dW` in the Ito
sense, solved by Euler-Maruyama whatever the method of the flows. Its unit is that of the stock per
square root of time, and halving the step does not change the spread of the results. In contrast
`random_normal` draws once per step, so its effect depends on the step.

```yaml
stocks:
  price: {initial: 100, net_flow: drift * price, noise: volatility * price}
```

## Expressions

Operators: `+ - * / ** %`, comparisons, `and or not`, `a if condition else b`. Comparisons chain, as in `0 < x < 10`, but
a chain cannot stand in the middle of another. One equation may nest 180 levels; a sum of 180 terms counts as that many.
Built-in names: `time`, `time_step`, `initial_time`, `final_time`, `pi`.

| Group | Functions |
|---|---|
| Math | `abs sqrt exp ln log10 sin cos tan arcsin arccos arctan min max mod floor integer quantum` |
| Safe division | `zidz(a, b)` (0 if b = 0), `xidz(a, b, x)` |
| Logic | `if_then_else(condition, a, b)` |
| Test inputs (exact with every method, unlike `if time >= at`, which errs by up to half a step except with `euler`) | `step(height, at)`, `pulse(start, width)`, `pulse_train(start, width, period, end)`, `ramp(slope, start, end)` |
| Smoothing | `smooth(x, t)`, `smooth_i(x, t, initial)`, `smooth3`, `smooth3_i`, `smooth_n(x, t, initial, n)` |
| Material delays | `delay1(x, t)`, `delay1_i`, `delay3`, `delay3_i`, `delay_n(x, t, initial, n)` |
| Discrete | `delay_fixed(x, t, initial)`, `sample_if_true(condition, x, initial)`, `latch(on, off, at_least)`: 1 from the step after `on` holds until the step after `off` does, and at least that long |
| Trend | `trend(x, average_time, initial)`, `forecast(x, average_time, horizon)` |
| Noise | `random_uniform(min, max)`, `random_normal(min, max, mean, sd)`: one draw per time step; `random_exponential(mean)` |
| Initialisation | `initial(x)`, `active_initial(x, x_at_start)` |
| Array | `sum prod vmin vmax` |

## Good to know

- Names of functions and built-ins are reserved (`forecast`, `step`, `time`, ...).
- In YAML, quote equations inside `{...}` that contain a comma, and any with `[...]` or `: `.
- Choose `step` well below the shortest time constant (a quarter or less). Halve it: results
  should hardly change. Use `euler` for models with noise or decision rules, `rk4` for smooth ones.
- `stiff` is for models that mix very fast and very slow processes, where other methods need tiny
  steps. `step` is then only the interval at which test inputs, noise and discrete parts change.
- `non_negative` stocks are exact with `euler`; other methods keep them positive approximately.
- Units are optional. `stockflow validate` compares those that are given; simple plurals are equal
  (`week`, `weeks`), and `dimensionless` or `1` marks pure numbers.
- `range: [min, max, increment]` only sets up sliders. It does not limit values.
- YAML aliases (`&x`, `*x`) and duplicate keys are rejected.
