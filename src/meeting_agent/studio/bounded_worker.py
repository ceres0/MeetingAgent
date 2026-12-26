"""Wall-clock and memory bounds for optional native and document processing."""

import json
import os
import subprocess
import sys
import threading
import time

import psutil


def run_worker(
    command: list[str],
    data: bytes,
    *,
    timeout: float,
    memory: int,
    max_output: int,
    error,
    prefix: str,
):
    """Run one isolated, trusted package entry point with no inherited app credentials."""
    deadline = time.monotonic() + timeout
    env = (
        {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
        if os.name == "nt" and "SYSTEMROOT" in os.environ
        else {}
    )
    with subprocess.Popen(
        [sys.executable, "-I", "-B", *command],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    ) as child:
        try:
            watch = psutil.Process(child.pid)
            if time.monotonic() >= deadline:
                raise error(prefix + "_timeout")
            if watch.memory_info().rss > memory:
                raise error(prefix + "_budget")
            done = threading.Event()

            def monitor():
                while not done.wait(0.08):
                    try:
                        if watch.memory_info().rss <= memory:
                            continue
                    except psutil.NoSuchProcess:
                        return
                    except psutil.Error:
                        pass
                    child.kill()
                    return

            watcher = threading.Thread(target=monitor, daemon=True)
            watcher.start()
            try:
                # One call owns the entire input. A short communicate()
                # timeout followed by a read-only retry can leave a large
                # pipe unwritten when the interpreter takes time to start.
                content, _ = child.communicate(
                    data, timeout=max(0.001, deadline - time.monotonic())
                )
            except subprocess.TimeoutExpired:
                raise error(prefix + "_timeout") from None
            finally:
                done.set()
                watcher.join()
            if child.returncode or len(content) > max_output:
                raise error(prefix + "_budget")
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
    return json.loads(content)
