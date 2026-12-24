# Deeper analysis

| Question | Study |
|---|---|
| Under which conditions does it go wrong? | Scenario discovery |
| Is there a point of no return? | Tipping points |
| What should we find out before deciding? | Value of information |
| Which constants matter for a result? | Sensitivity (`stockflow sensitivity`) |
| What is the best compromise between goals? | Policy search (`stockflow policy`) |

The first three are described here. Definitions: [model format](../model-format.md); methods and limits:
[methods](../../packages/engine/docs/methods.md).

## Scenario discovery

Runs the model with thousands of combinations of constants, marks those in which an outcome happens, and finds
simple conditions that describe them.

```sh
uv run stockflow discover examples/outbreak-response.yaml overload
```

In the example, the first box says: *infection probability above 0.026, hospital share above 0.025 and restricted
contacts above 5.0*. Its **coverage** is 82%: that share of all overloads falls under the conditions. Its **density** is
81%: under the conditions, that share of the runs is an overload. Stricter conditions raise density and lower
coverage; the result shows the trade-off. Only limits that are very unlikely to be chance are kept (p below 0.001).

The answer depends on the ranges that you give. It describes the model, not how likely the conditions are.

## Tipping points

Follows the steady states while one constant changes, and finds where one disappears or starts to oscillate.

```sh
uv run stockflow tipping examples/shallow-lake.yaml phosphorus_inflow 0 0.4
```

The lake stays clear until the inflow reaches 0.2425; then it jumps to a turbid state with more than four times the phosphorus.
Lowering the inflow again does not bring it back: from 0 to 0.2425 both states are stable, and the past decides.

It needs a model whose equations do not depend on time or chance, and stops after ten seconds. If it says that the
search is incomplete, choose a narrower range. In the interface: tab *Equations*, *Tipping points*.

## Value of information

Compares options (scenarios) over many possible futures and asks how much better the choice would be if a constant
were known first.

```sh
uv run stockflow information examples/outbreak-response.yaml what_to_measure
```

In the example, late measures are cheaper in 78% of the futures, yet starting early is the better choice on average,
because the bad futures are very expensive. Knowing everything would be worth 9.5 million euro, and the hospital share
alone about 5.1 (4.2 to 6.1). **No study is worth more than that.** The values of single constants do not add up to
the total. All numbers of the example are invented.
