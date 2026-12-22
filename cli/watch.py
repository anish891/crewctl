import os
import signal
import subprocess
import sys
import tempfile
from monitoring.dashboard import audit_log_end, run_dashboard
from utils.logger import get_logger

logger = get_logger("cli.watch")

def _stop(proc: subprocess.Popen) -> None:
    """Stops the command and everything it started, not only the shell around it."""
    if proc.poll() is not None:
        return
    if os.name == "posix":
        os.killpg(proc.pid, signal.SIGTERM)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()

def watch_command(command: str) -> None:
    """
    Runs a shell command typed by the user and shows the live dashboard until it
    ends. Ctrl-C stops the command. Its exit code becomes the exit code of crewctl.
    """
    logger.info(f"Starting watched subprocess: '{command}'")
    # Taken before the start, so older runs are skipped and no new event is missed
    start_position = audit_log_end()

    # A file instead of a pipe: a full pipe would block the command
    with tempfile.TemporaryFile("w+", errors="replace") as output:
        # shell=True is intended: the command is the user's own, like in a terminal
        proc = subprocess.Popen(
            command,
            shell=True,  # nosemgrep: subprocess-shell-true
            stdin=subprocess.DEVNULL, stdout=output,
            stderr=subprocess.STDOUT, start_new_session=os.name == "posix",
        )
        try:
            run_dashboard(start_position=start_position, should_stop=lambda: proc.poll() is not None)
            code = proc.wait()
        except KeyboardInterrupt:
            logger.info("Watch command terminated by user. Stopping subprocess...")
            _stop(proc)
            sys.exit(130)

        if code != 0:
            output.seek(0)
            sys.stderr.write(f"\n[Watch Error] Command '{command}' exited with return code {code}\n")
            sys.stderr.write(output.read()[-4000:] + "\n")
            sys.exit(code)
