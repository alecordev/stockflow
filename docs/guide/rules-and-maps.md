# Rules, maps and flows between places

## A policy that reacts

A rule changes constants while a condition holds:

```yaml
rules:
  measures:
    when: bed_use > start_level
    until: bed_use < end_level
    at_least: 14
    set: {contacts: restricted_contacts}
```

- Two thresholds avoid switching on and off every day. `at_least` sets the shortest duration.
- `measures.active` is 0 or 1, and `contacts_in_force` is the value that acted. Both can be charted.
- A rule acts from the step after its condition became true.
- If `when` still holds when a rule ends, it starts again at once.
- Thresholds are ordinary constants, so sensitivity, optimisation and a policy search can vary them. In
  `examples/outbreak-response.yaml` the policy `thresholds` looks for the best ones.

In the interface, rules are edited in the diagram editor, and charts shade the periods in which they were active.

## Flows between places

Use a second dimension with the same elements for the destinations:

```yaml
dimensions: {region: [coast, valley], destination: [coast, valley]}
auxiliaries:
  moves:
    dims: [region, destination]
    equation: "leaving[region] * attraction[destination] / sum(attraction[:])"
```

## Maps

```yaml
maps:
  regions:
    dimension: region
    coordinates: plane
    places: {coast: [0, 0], valley: [4, 2]}
    color: population
    size: jobs
    flows: moves
```

Circles take their colour and size from two variables, arrows their width from the flows. `geographic`
coordinates are longitude and latitude. The colour scale is the same for the whole run, so moments can be
compared. No map tiles are loaded from the internet: outlines come from the model, and the interface can read them
from a GeoJSON file. Example: `examples/regional-migration.yaml`. Reference:
[model format](../model-format.md#maps).
