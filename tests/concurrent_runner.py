"""Subprocess entry point: `python -m tests.concurrent_runner <app>.<scenario> '<json params>'`."""

import importlib
import json
import os
import sys


def main(argv: list[str]) -> None:
    name = argv[1]
    params = json.loads(argv[2]) if len(argv) > 2 else {}
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    import django

    django.setup()

    from django.core.management import call_command

    call_command("migrate", verbosity=0)

    app, scenario = name.rsplit(".", 1)
    module = importlib.import_module(f"tests.concurrent_scenarios.{app}")
    result = getattr(module, scenario)(**params)
    print(json.dumps(result))


if __name__ == "__main__":
    main(sys.argv)
