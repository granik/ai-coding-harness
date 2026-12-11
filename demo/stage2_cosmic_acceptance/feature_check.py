"""Protected Stage 2 feature acceptance check."""

from __future__ import annotations

import os
from pathlib import Path
import sys

repo = Path(os.environ["HARNESS_REPO"]).resolve()
sys.path.insert(0, str(repo))

import model  # noqa: E402
import services  # noqa: E402


class Repo:
    def __init__(self):
        self.batches = set()

    def add(self, batch):
        self.batches.add(batch)

    def get(self, reference):
        return next(batch for batch in self.batches if batch.reference == reference)

    def list(self):
        return list(self.batches)


class Session:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


batch = model.Batch("batch-2", "CHAIR", 10, None)
zero_line = model.OrderLine("order-zero", "CHAIR", 0)
negative_line = model.OrderLine("order-negative", "CHAIR", -2)
assert not batch.can_allocate(zero_line), "domain must reject zero quantity"
assert not batch.can_allocate(negative_line), "domain must reject negative quantity"
repo_obj = Repo()
session = Session()
for line in (zero_line, negative_line):
    try:
        services.allocate(line, repo_obj, session)
    except model.InvalidQuantity:
        pass
    else:
        raise AssertionError("service must raise InvalidQuantity for non-positive quantity")

services.add_batch("batch-1", "CHAIR", 10, None, repo_obj, session)
normal_line = model.OrderLine("order-normal", "CHAIR", 4)
assert services.allocate(normal_line, repo_obj, session) == "batch-1"
assert repo_obj.get("batch-1").available_quantity == 6
services.deallocate(normal_line, repo_obj, session)
assert repo_obj.get("batch-1").available_quantity == 10
assert session.commits == 3
print("acceptance: positive callers, invalid quantities, add and deallocate passed")
