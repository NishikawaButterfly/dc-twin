# ADR 0004: Serve each load as far as the earlier loads allow, by any route

- Status: Accepted
- Date: 2026-12-26
- Decision owners: Project maintainers

## Context

The allocation served one load after the other, and fixed the route of each load before it looked at the next one. Of two equally short routes it took the one whose component IDs sort first. So the route of a first load could block a second load, and other names could free it (#108).

Two utilities of 100 W feed one bus each. A first load of 100 W is on both buses, and a second one on bus X alone. When the first load took bus X, the second got nothing and 100 W stayed unused. With the names of the utilities exchanged, both loads were served.

Sources had the same defect. The live sources served all loads before any UPS did, so a live source could serve a load that a UPS reaches as well, and leave a load that no UPS reaches without power.

## Decision

### Objective

In each interval, among the flows that respect ratings, positions, availability and source eligibility:

1. The loads go in the order `(priority, service_order, component_id)`. The first load receives as much as the network can give it. Each next load receives as much as the network can give it while the earlier loads keep theirs. All eligible sources count, live and stored.
2. With these powers fixed, the live sources supply as much as they can. The UPS units supply the rest.
3. With that fixed too, the UPS units go in the order of their IDs, and each supplies as much as it can.

The first rule fixes the *power* of the earlier loads and not their route. This is a lexicographic maximum: one watt for an earlier load counts for more than any power for the later ones.

### Algorithm

Both passes use augmenting paths on a residual network, as in the maximum-flow method of [Ford and Fulkerson (1956)](https://doi.org/10.4153/CJM-1956-045-5). Each path is a shortest one, found breadth first, as in [Edmonds and Karp (1972)](https://doi.org/10.1145/321694.321699), so the number of steps does not depend on the ratings.

1. **Powers.** The network has every eligible source from the start. The loads get their edge to the sink one at a time, in allocation order, with their demand as its capacity. After each one, the flow is raised until no path is left. What it gains is the power of that load.
2. **Routes.** A new network has an edge to the sink for each load, with the power of the first pass as its capacity. The flow is raised from the live sources first, and then from each UPS in the order of the IDs.

### Why this reaches the objective

- **An earlier load loses nothing.** Before load *k* gets its edge, no path to the sink is left. So a path found afterwards ends with the edge of load *k*. It ends where it first meets the sink, so it does not go back through the edge of an earlier load. On its way it can move the earlier loads to other routes.
- **No other flow is better.** Let *F(k)* be the maximum flow to the loads 1 to *k* together. After load *k* the flow is *F(k)*, so load *k* receives *F(k) - F(k - 1)*. Take a flow that gives the loads before *k* the same powers and load *k* more. It would give the first *k* loads more than *F(k)* together, which no flow can.
- **The live sources supply as much as they can.** The second pass raises them to a maximum flow before a UPS is present. A path found later starts at the source node and does not come back to it, so it does not reduce what an earlier source supplies.
- **The second pass delivers every power.** The flow of the first pass fits in its network, so its maximum flow is their sum. The engine checks this at each solve, and that the UPS units supply what is served less the maximum live flow.

All capacities are integers of watts, so all flows are too.

### What names can change

The maximum flows *F(k)*, the live supply and the stored supply are properties of the network. Other names for its components and connections do not change them. Three things can still depend on names:

- **Loads with the same `priority` and `service_order`.** The `component_id` decides which goes first. Of the three, this is the one place where a name decides who is served in an interval. Give the loads different `service_order` values to avoid it.
- **Routes.** `source_power_w` and `connection_flow_w` are one possible routing. Live sources hold no energy, so another routing between them changes nothing later in the run.
- **The split between UPS units.** Two of them can sometimes share the stored supply in more than one way. The split decides which battery empties first, and so what a load receives afterwards.

The engine reports the third one. It tests at each solve whether a UPS that supplies power can hand some of it to a UPS with capacity left, along the residual network. If so, the split is not unique. For the first such interval, the result has the entry `stored_split_not_unique` among its explanations, with the least and the most power of each UPS whose share can vary. The least is what the other units cannot supply, and the most is what the unit can supply alone, with the powers of the loads and the live supply fixed. `dc-twin compare` names the results that have the entry.

### Transfers at the same time

Two transfers at the same time could open and close the same connection. The event that came last by its ID decided, so the names of events could change what a load receives. Validation now refuses them with `scenario.contradictory_transfers`.

## Consequences

### Positive

- A load stays short when no routing can give it more without taking power from an earlier load, and not because of a route that was taken first.
- A UPS supplies a load when that frees a live source for a load that would otherwise be short.
- The redundancy evidence uses the same method, so it no longer depends on names either.

### Negative

- The routes of an interval are harder to follow by hand, because a later load can move an earlier one. The powers can still be checked by hand, with one maximum flow for each load.
- A run that stops with `scenario.temporal_precision` has no result, so nothing reports that its split was not unique. With other IDs it can run to its end.
- The rule looks at one interval at a time. It does not save a battery for a more important load later in the run.
- An engine of this version gives other results than an earlier one for some designs.

## Alternatives considered

### Keep the routes and try other orders of the names

Rejected. It would need many runs for each design, and could still miss the best routing.

### Solve one linear program for each load

Rejected. It gives the same powers. It would add a solver as a dependency, and arithmetic in floating point.

### Split the stored supply evenly, or by energy

Rejected for now. Either rule would remove the dependence on names for some designs. But it is a statement about how the UPS units share load, which the version 1 inputs do not make.

## Compatibility

The version 1 schemas do not change. The new entry is in `explanations`, whose keys the result schema leaves open, and it is present when the split is not unique. `connection_flow_w` now has each closed connection between available components in each interval, at 0 W too, as the user guide already said.

Content changes, so the engine version is `2.0.0-dev.3`, by the rules of [ADR 0003](0003-engine-version.md). A scenario with contradictory transfers, which ran before, is now refused.

## Verification

`tests/test_capacity.py` compares the powers with two searches that share no code with the engine. One tries every assignment of three feeds to three loads, for the 265 such networks and each order of the feed names. The other computes the maximum flows *F(k)* of 300 made-up networks with another algorithm, each under three sets of names. The same second search checks the live supply, the order of the UPS units and the ranges of their split. `tests/test_engine.py` compares whole runs under other names.
