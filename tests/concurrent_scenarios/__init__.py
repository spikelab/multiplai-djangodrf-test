"""Thread scenarios run by tests.concurrent_runner. Shared helpers live here."""

import threading

from django.db import connections

JOIN_TIMEOUT_SECONDS = 120


def _body(response):
    # DRF sends an empty 204 without Content-Type, and response.json() then raises TypeError.
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return response.content.decode(errors="replace")


def race(*calls) -> list[dict]:
    """Release one thread per call together on a barrier; return each call's status and body.

    Each thread gets its own database connection and closes it before exiting. An exception
    raised by the view (the test client re-raises it) is reported as status 500. A thread that
    is still running after its join timeout, or that ended without a result, raises
    RuntimeError naming the call, so the scenario fails with that message.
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

    # Daemon threads, so a hung call cannot keep the subprocess alive after the error below.
    threads = [
        threading.Thread(target=worker, args=(i, c), daemon=True) for i, c in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=JOIN_TIMEOUT_SECONDS)

    hung = [i for i, thread in enumerate(threads) if thread.is_alive()]
    if hung:
        raise RuntimeError(
            f"race: call(s) {hung} still running after {JOIN_TIMEOUT_SECONDS}s; a thread hung"
        )
    missing = [i for i, result in enumerate(results) if result is None]
    if missing:
        raise RuntimeError(f"race: call(s) {missing} ended without recording a result")
    return results


def race_calls(*calls) -> list[dict]:
    """Release one thread per plain call together on a barrier; report how each one ended.

    Each result is `{"returned": bool, "error_type": str | None, "error": str | None}`. Like
    `race`, each thread closes its own connection, and a hung thread or a missing result raises
    RuntimeError.
    """
    barrier = threading.Barrier(len(calls))
    results: list[dict | None] = [None] * len(calls)

    def worker(index, call):
        try:
            barrier.wait(timeout=60)
            call()
            results[index] = {"returned": True, "error_type": None, "error": None}
        except Exception as exc:
            results[index] = {
                "returned": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=worker, args=(i, c), daemon=True) for i, c in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=JOIN_TIMEOUT_SECONDS)

    hung = [i for i, thread in enumerate(threads) if thread.is_alive()]
    if hung:
        raise RuntimeError(
            f"race_calls: call(s) {hung} still running after {JOIN_TIMEOUT_SECONDS}s; a thread hung"
        )
    missing = [i for i, result in enumerate(results) if result is None]
    if missing:
        raise RuntimeError(f"race_calls: call(s) {missing} ended without recording a result")
    return results
