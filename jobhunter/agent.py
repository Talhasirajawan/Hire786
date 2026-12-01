"""The local WorkyAI agent (AI Agent Backend/script_agent.exe) that writes tailored CVs and cover letters.
`main.py serve` starts it on 127.0.0.1:8000 and stops it, with all its child processes, when the dashboard exits.
The dashboard's AI Application button talks to it through AI Agent Frontend/test.py (POST /apply)."""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8000"
EXE = Path(__file__).resolve().parents[1] / "AI Agent Backend" / "script_agent.exe"


def api_ready():
    """True if the WorkyAI API answers on port 8000, False if nothing listens there.
    Raises RuntimeError if something else is on that port."""
    try:
        with urllib.request.urlopen(f"{URL}/openapi.json", timeout=1) as response:
            spec = json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Port 8000 is occupied, but is not the WorkyAI API (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        not_listening = isinstance(reason, TimeoutError) or (
            isinstance(reason, OSError)
            and (reason.errno in (61, 111, 10061) or getattr(reason, "winerror", None) == 10061)
        )
        if not_listening:
            return False
        raise RuntimeError(f"Could not check the WorkyAI API on port 8000: {reason}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("Port 8000 returned invalid WorkyAI API metadata.") from exc
    if not isinstance(spec, dict) or "/apply" not in spec.get("paths", {}):
        raise RuntimeError("Port 8000 is responding, but it does not expose the WorkyAI /apply API.")
    return True


def stop(process):
    """Stop an agent started by start(), including its child processes on Windows. None is fine."""
    if process is None:
        return
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            stop_process_tree(process.pid)
        except RuntimeError:
            if process.poll() is None:
                raise
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def stop_process_tree(root_pid):
    try:
        result = subprocess.run(
            ["taskkill.exe", "/PID", str(root_pid), "/T", "/F"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Timed out stopping WorkyAI process tree for PID {root_pid}.") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not stop WorkyAI process tree: {exc}") from exc
    if result.returncode:
        raise RuntimeError(f"Could not stop WorkyAI process tree: {result.stderr.strip()}")


def existing_pids(exe):
    """PIDs of script_agent.exe processes started from this exact file (Windows only)."""
    if sys.platform != "win32":
        return []
    exe_text = str(exe).replace("'", "''")
    script = (
        'Get-CimInstance -ClassName Win32_Process '
        "-Filter \"Name = 'script_agent.exe'\" "
        f"| Where-Object {{ $_.ExecutablePath -eq '{exe_text}' }} "
        "| Select-Object -ExpandProperty ProcessId"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode:
        return []
    pids = []
    for line in result.stdout.splitlines():
        try:
            pids.append(int(line.strip()))
        except ValueError:
            pass
    return pids


def stop_existing(exe):
    for pid in existing_pids(exe):
        stop_process_tree(pid)


def start(exe=EXE):
    """Start the agent and wait until its API answers. Returns the process, or None if the bundle is missing.
    An agent left running from an earlier session is stopped first so this dashboard owns the one it uses."""
    if not exe.is_file():
        print("WorkyAI agent bundle not found; Auto Apply will need the agent started separately.")
        return None
    if api_ready():
        print("Stopping the existing WorkyAI agent so HIRETRON can manage it.")
        stop_existing(exe)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if not existing_pids(exe) and not api_ready():
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("The previous WorkyAI agent did not stop before restart.")

    print("Starting the WorkyAI agent.")
    process = subprocess.Popen([str(exe)], cwd=exe.parent)
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"WorkyAI agent exited during startup (code {process.returncode}).")
            if api_ready():
                print("WorkyAI agent is ready on http://127.0.0.1:8000.")
                return process
            time.sleep(0.5)
    except Exception:
        stop(process)
        raise
    stop(process)
    raise RuntimeError("WorkyAI agent did not become ready within 30 seconds.")


def restart(process):
    """Stop the given agent, wait until port 8000 is free, start a fresh one (used after cancelling a request)."""
    stop(process)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not api_ready():
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("The previous WorkyAI agent did not stop before restart.")
    return start()
