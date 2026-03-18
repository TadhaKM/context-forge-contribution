"""Analyze Alembic migration chain to find broken references and suggest fixes."""
import os
import re

versions_dir = "mcpgateway/alembic/versions"
revisions = {}

for f in os.listdir(versions_dir):
    if not f.endswith(".py"):
        continue
    content = open(os.path.join(versions_dir, f), encoding="utf-8", errors="replace").read()
    rev_match = re.search(r'(?:^|\n)revision(?::\s*str)?\s*=\s*"([^"]+)"', content)
    # Try tuple/list down_revision first
    down_multi = re.search(r'down_revision.*?=\s*\(([^)]+)\)', content)
    down_single = re.search(r'down_revision.*?=\s*"([^"]+)"', content)
    
    if rev_match:
        r = rev_match.group(1)
        if down_multi:
            # Extract all quoted strings from the tuple
            downs = re.findall(r'"([^"]+)"', down_multi.group(1))
        elif down_single:
            downs = [down_single.group(1)]
        else:
            downs = []
        revisions[r] = {"file": f, "downs": downs}

# Build children map
children_map = {}
for r, info in revisions.items():
    for d in info["downs"]:
        children_map.setdefault(d, []).append(r)

# Find heads
all_revs = set(revisions.keys())
referenced_as_down = set()
for r, info in revisions.items():
    for d in info["downs"]:
        referenced_as_down.add(d)
heads = all_revs - referenced_as_down

# Find broken references
broken = {}
for r, info in revisions.items():
    for d in info["downs"]:
        if d not in revisions:
            broken.setdefault(r, []).append(d)

print(f"Total migrations: {len(revisions)}")
print(f"Heads ({len(heads)}): {sorted(heads)}")
print(f"Broken references ({len(broken)}):")
for r, ds in broken.items():
    print(f"  {r} ({revisions[r]['file']}) -> {ds} (MISSING)")

# Find roots (no down_revision)
roots = [r for r, info in revisions.items() if not info["downs"]]
print(f"\nRoots ({len(roots)}): {sorted(roots)}")
for r in sorted(roots):
    print(f"  {r} ({revisions[r]['file']})")

# Trace chains from each head
print("\n=== Chains from each head ===")
for h in sorted(heads):
    chain = []
    cur = h
    visited = set()
    while cur and cur in revisions and cur not in visited:
        visited.add(cur)
        chain.append(cur)
        downs = revisions[cur]["downs"]
        if len(downs) == 1:
            cur = downs[0]
        elif len(downs) > 1:
            chain.append(f"MERGE({downs})")
            break
        else:
            break
    missing = cur if cur and cur not in revisions else None
    chain_str = " -> ".join(chain)
    if missing:
        chain_str += f" -> [{missing} MISSING]"
    elif not revisions.get(cur, {}).get("downs"):
        chain_str += " -> (root)"
    print(f"  {chain_str}")

# Merge migrations detail
print("\n=== Merge migrations ===")
for r, info in revisions.items():
    if len(info["downs"]) > 1 or "merge" in info["file"].lower():
        print(f"  {r} ({info['file']}) -> downs={info['downs']}")
