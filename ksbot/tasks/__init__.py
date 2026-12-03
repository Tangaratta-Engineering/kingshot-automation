"""Task registry."""
from __future__ import annotations

import importlib
import logging

from ksbot.config import Config

log = logging.getLogger("ksbot.tasks")

# config flag -> (module, class)
_TASKS = (
    ("construction", "ksbot.tasks.construction", "ConstructionTask"),
    ("troop_training", "ksbot.tasks.troop_training", "TroopTrainingTask"),
    ("tech_research", "ksbot.tasks.tech_research", "TechResearchTask"),
    ("auto_join", "ksbot.tasks.auto_join", "AutoJoinTask"),
)


def build_tasks(config: Config) -> list:
    """Instantiate enabled tasks; tasks whose module is not written yet are skipped with a warning."""
    tasks = []
    for key, module, cls in _TASKS:
        if not getattr(config.tasks, key).enabled:
            continue
        try:
            mod = importlib.import_module(module)
        except ModuleNotFoundError as e:
            if e.name != module:
                raise  # a real missing dependency inside the module
            log.warning("task %s is enabled but %s does not exist yet; skipping", key, module)
            continue
        tasks.append(getattr(mod, cls)(config))
    return tasks
