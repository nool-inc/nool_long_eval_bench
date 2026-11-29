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
and minimum scale. Executable repository fixtures and held-out behavioral
oracles are mandatory admission gates in the v2 protocol; no paid confirmatory
run may begin until those gates and the frozen observed Nool plan are present.
