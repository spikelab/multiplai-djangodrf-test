"""Thread scenarios run by tests.concurrent_runner. Shared helpers live here."""

import threading

from django.db import connections


def _body(response):
    try:
        return response.json()
    except ValueError:
        return response.content.decode(errors="replace")


def race(*calls) -> list[dict]:
    """Release one thread per call together on a barrier; return each call's status and body.

    Each thread gets its own database connection and closes it before exiting. An exception
    raised by the view (the test client re-raises it) is reported as status 500.
    """
    barrier = threading.Barrier(len(calls))
    results: list[dict | None] = [None] * len(calls)

    def worker(index, call):
        try:
            barrier.wait(timeout=60)
            response = call()
            results[index] = {"status": response.status_code, "body": _body(response)}
        except Exception as exc:
            results[index] = {"status": 500, "body": repr(exc)}
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    return results
