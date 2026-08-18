"""Run the collection schedules.

    python scripts/serve_flows.py

Long-running: it holds the scheduler and executes each flow when its cron fires,
so it belongs in a supervised container rather than a shell. `pipeline/
deployments.py` owns the cadence; this only binds those specs to the flow
objects and hands them to Prefect.

Nothing here decides when anything runs. If a schedule looks wrong, change
deployments.py — the specs are asserted in tests, and this file is not.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from prefect import serve
from prefect.schedules import Cron

from pipeline.deployments import TIMEZONE, deployment_specs
from pipeline.flows import collect_source, dedup_catalogue

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

#: Flow name as written in the specs -> the flow itself.
FLOWS = {
    "collect-one-source": collect_source,
    "dedup-catalogue": dedup_catalogue,
}


def deployments() -> list:
    """Bind every spec to its flow, failing loudly on a spec that names a flow
    this process cannot run."""
    bound = []
    for spec in deployment_specs():
        flow = FLOWS.get(spec["flow"])
        if flow is None:
            raise KeyError(
                f"Deployment {spec['name']!r} names flow {spec['flow']!r}, "
                f"which is not served here. Known: {sorted(FLOWS)}"
            )
        bound.append(
            flow.to_deployment(
                name=spec["name"],
                schedule=Cron(spec["cron"], timezone=TIMEZONE),
                parameters=spec["parameters"],
            )
        )
    return bound


if __name__ == "__main__":
    served = deployments()
    for spec in deployment_specs():
        logging.info("scheduling %s cron=%r tz=%s", spec["name"], spec["cron"], TIMEZONE)
    serve(*served)
