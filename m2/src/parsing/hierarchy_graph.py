"""Graph checks shared by hierarchy construction and Parquet validation."""

from collections.abc import Mapping


def find_cycle(parents: Mapping[str, set[str]]) -> str | None:
    """Return a node on a cycle, leaving self-loop diagnostics to callers."""
    # Iterative DFS handles deep hierarchies. Sorted traversal keeps the
    # reported node stable when there are several cycles or parents.
    state: dict[str, int] = {}  # 1 = on the current path, 2 = finished
    for start in sorted(parents):
        if state.get(start) == 2:
            continue
        state[start] = 1
        stack = [(start, iter(sorted(parents.get(start, ()))))]
        while stack:
            current, neighbours = stack[-1]
            for neighbour in neighbours:
                if neighbour == current:
                    continue
                if state.get(neighbour) == 1:
                    return neighbour
                if neighbour not in state:
                    state[neighbour] = 1
                    stack.append((neighbour, iter(sorted(parents.get(neighbour, ())))))
                    break
            else:
                state[current] = 2
                stack.pop()
    return None
