# Workspace evolution tier

This tier complements the fast `workspace_service` conformance smoke. It is a
longitudinal systems benchmark: three episodes modify the same four-repository
workspace, and every episode inherits the landed state and defects of the one
before it.

The 22 tasks include disjoint work, dependency chains, a deliberate same-file
conflict, two breaking-contract migrations, a compatibility window and a
rollback exercise. Task weights are frozen before outcomes and support partial
credit. Declared footprints are information supplied equally to the structured
SDD and Nool arms; the home-repository arm receives prose only.

The corpus validator checks the graph, waves, task weights, conflict presence
and minimum scale. `fixture.py` materializes healthy starter and reference
workspaces. The held-out scorer combines per-task structural oracles with
repository syntax and test health; its tests remove every reference marker in
turn and require rejection. `observed_plan_v2.json` is captured from an actual
no-spend `nool fleet plan --semantic` run over reviewed task criteria.

`smoke.py` reconciles all of these artifacts. Paid confirmatory execution stays
disabled until the model runner and Docker launcher for this tier are landed;
the smoke-ready status is not permission to collect outcomes.
