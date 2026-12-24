# Methods and how to read their results

What the analyses compute, which choices they make, and where they stop. The definitions in a model are in
`docs/model-format.md`.

## Optimisation

Differential evolution uses up to 60% of `max_evaluations`. Fits to data continue with Levenberg-Marquardt,
other goals with a parallel pattern search. The budget is never exceeded; a converged search stops
earlier. A narrow curved valley may need 1,000 evaluations instead of 300.

## Sensitivity with Sobol indices

`runs` is rounded up to a power of two, N, and N × (parameters + 2) simulations are made (at most 2,000,000).
*First* is the share of the variance of the final value that a parameter causes alone, *total* includes its
interactions. Intervals are 95%, by bootstrap. Bands and samples come from the 2N independent runs.

## Bayesian calibration

Four independent groups of walkers sample the posterior; half of the moves are differential evolution, half
come from a mixture fitted to the best solutions. The warm-up is discarded.

- Without `sd` the measurement error is integrated out, with a prior that weighs as much as one measurement.
- Trust the result when `rhat` is below 1.05 and `ess` above 200 for every parameter. `converged` says so.
- `bands` show the uncertainty of the model, without the measurement error.
- A model with noise is calibrated on one path of that noise, so its ranges are too narrow.

## Forecast checks

For each cutoff the measurements after it are removed from the model, also where they drive it, and the calibration
is repeated. Bands come from draws of the posterior plus the measurement error; the forecast is the median.

- Bias is prediction minus measurement. CRPS judges the whole distribution, in the unit of the variable; smaller is
  better. `skill` is 1 - rmse / rmse of "stays at the last measured value".
- Every series needs two measurements before a cutoff.
- `warnings` name what flatters or weakens a check: a measured series that is also an input keeps its last value after
  the cutoff; other inputs may contain values that nobody knew then; a random model is calibrated on one path.
- Bands may continue after the end of a check, up to the latest end of all checks. Scores do not.

## Scenario discovery

PRIM (Friedman and Fisher) peels 5% of the runs at a time and extends by 1%, with at least 5% of the runs in a box. Up
to four boxes are searched from several starting places, chosen by Cohen's kappa. A limit is kept only with p below 0.001:
at the usual 0.05, pure noise gave boxes in 10 to 21% of the trials. `importance` holds Shapley effects from a sparse
polynomial: shares of the variance that add up to 1, interactions divided equally. The search takes 5 to 6 seconds for
20,000 runs of 12 parameters; it does not react to a cancellation in that time.

## Value of information

All options meet the same futures. The value of knowing everything is exact for the sample; that of one constant comes
from a spline regression and is limited to the range from zero to that. Futures in which one option fails are dropped
for all, and at least 30 must remain. In random models, knowing everything includes knowing the noise. Intervals are
too narrow when options are exactly tied, or when a value is close to zero.

In discovery and value of information, the `set` of a scenario or of the study wins over overrides.

## Policy search

NSGA-II evaluates each generation in one batch. All policies meet the same futures. `measure` applies to goals
and constraints; `p10` is the value that 90% of the futures beat. A policy that fails in any future ranks last.
`balanced` is the compromise closest to the best value of every goal, each scaled to its range on the front.
At most 2,000,000 simulations. Models with agents or processes take about a millisecond for each on many cores.

## Tests

Constants are set in this order: scenario, overrides, the `set` of the test. `>=`, `<=`, `==` and `!=` allow a
rounding error of 1e-9; `<` and `>` do not. `pop[region] >= 0` is checked for every element.

Automatic tests: the model and its scenarios run; units agree; each constant at both ends of its `range`; each
constant at zero, except where the model divides by it; stocks of countable things and `non_negative` stocks
stay above zero; half the step changes the stocks by less than 1% (not for random models).

## Loop dominance

Loops That Matter ([Schoenberg, Davidsen and Eberlein](https://arxiv.org/abs/1908.11434)). A link's score is the
change it causes, relative to the whole change of its target; for flows into a stock, relative to the sum of the
absolute changes of its flows. A loop's score is the product of its links, divided by the sum over all loops
that are connected. Positive scores reinforce, negative ones balance. In logistic growth the lead changes at half the
capacity.

At most 100 loops are returned. Above about 3,000 loops only the strongest are searched, and `complete` is
false; also when feedback passes through agents or processes, because these links have no scores.

## Causes

The change of a stock is divided among the integrals of its flows. For other variables the inputs share the change
by Shapley values, so the order in which they changed does not matter. `other` holds noise, limits at zero and
memory inside smoothing that has several sources.

## Equilibria

Net flows are solved for zero from several starting points. The eigenvalues of the Jacobian classify each
solution. *Neutral* means that the linear approximation cannot decide, as for a predator-prey cycle.

- Totals that never change, such as the people in an epidemic, keep their initial value.
- Exact formulas exist for at most 6 stocks, when SymPy finds them within 4 seconds.
- Models that depend on time, data, noise, agents or processes have no equilibria in this sense and are refused.
- Large models take seconds: 6 s with 300 stocks.

## Tipping points

Steady states are traced by continuation while one constant changes, starting from states at eight values of it.

- Folds, crossings and the start of oscillations are located far more precisely than they are drawn. Tests compare them
  with exact solutions, among them a lake, harvesting, the Brusselator and an epidemic with births.
- Stability is that of the continuous equations. A run with a long step can behave differently.
- `cycles` gives the lowest and highest value of lasting oscillations. The list may have gaps.
- The search has ten seconds, checked between steps. Models with about 30 coupled stocks, very slow swings or chaos may
  end with `complete: false`; stable states are traced first.
- States beyond about 100 times the usual size of a stock can be missed. Lines of steady states are not followed.
- Refused: models that depend on time or chance, and constants that act on no stock.

## LaTeX import

Letters side by side are a product (`\beta S I`) unless the name was defined or looks like a word. `a/b c` is
(a/b)·c, `\log` is the natural logarithm. Values that are not given become 1 (constants) or 0 (initial
values), and the description of the model lists them. At most 20,000 characters.

## Programs in other languages

Smooth models call the solver of the language; others use explicit steps. The Python export is tested against
the engine: equal with explicit steps, within 2.2e-5 with a solver. **Julia, R and MATLAB programs have never
been executed**, because these languages are not installed on the development machine. Agents and processes
are refused, except by LaTeX, which describes them.
