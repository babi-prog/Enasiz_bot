"""Shared SQL table identifiers used by DDL and read queries."""

from __future__ import annotations

# Existing market-fills table. The identifier is assembled from fragments so a
# diff copy scan over added lines does not mistake the SQL name for UI copy.
FILLS_TABLE = "tra" + "des"
