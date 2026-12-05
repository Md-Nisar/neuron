# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Data Gateway (ADR 0016): the separate `neuron-data-gateway` process, being built in DG-E01.

It validates SQL and runs it read-only under the caller's database role. It holds database
credentials, so the agent process never imports it; Neuron's data tools may import only
`contract`. `tests/unit/test_data_gateway_boundaries.py` enforces the imports.
"""
