"""Resolve trusted task instructions at setup. Only the selected profile reaches the model."""
from dataclasses import asdict, replace
import json
from pathlib import Path

from .agent import QUESTIONS
from .capabilities import Skill
from .evidence import fingerprint


def task_profiles(profile, path):
    if path is None:
        return {}
    spec = json.loads(Path(path).read_text(encoding='utf-8'))
    if set(spec) != {'version', 'tasks'} or spec['version'] != 1 or not isinstance(spec['tasks'], dict):
        raise ValueError('Expected a version 1 task skill map')
    profiles = {}
    for task, entries in spec['tasks'].items():
        if task not in QUESTIONS or not isinstance(entries, list) or not entries:
            raise ValueError('Expected a recognised clinician task and a nonempty skill list')
        skills = tuple(Skill(**entry) for entry in entries)
        # Profile validation checks duplicate names and all required capabilities.
        profiles[task] = replace(profile, skills=profile.skills + skills)
    return profiles


def task_receipt(task, profile):
    """Bind the clinician selection to the effective profile recorded at engine start."""
    return dict(clinician_task=task, task_profile_sha256=fingerprint([task, asdict(profile)]))
