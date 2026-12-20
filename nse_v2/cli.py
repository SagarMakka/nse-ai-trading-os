import argparse
import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import time
import select
import shutil
from dataclasses import fields
from pathlib import Path

from .config import Config
from .auth import save_interactive
from .status import acquire_owner, current_status, owner_present, render, request
from .supervisor import run_supervisor
from .types import FoundationError
from .doctor import run_doctor


def child_arguments(config: Config) -> list[str]:
    args = []
    for field in fields(config):
        value = getattr(config, field.name)
        if value is None:
            continue
        option = "--" + field.name.replace("_", "-")
        if field.name == "universe":
            args.extend((option, ",".join(value)))
            continue
        if isinstance(value, bool):
            if value:
                args.append(option)
        else:
            args.extend((option, str(value)))
    return args


def start(config: Config) -> dict:
    if _systemd_managed(config):
        subprocess.run(["systemctl", "start", "nse-v2.service"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            status = current_status(config)
            if status.get("process") in {"ALIVE", "OWNER_PRESENT_UNRESPONSIVE"}:
                return status
            time.sleep(0.1)
        return current_status(config)
    config.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    deadline = time.monotonic() + 2
    while True:
        fd = acquire_owner(config, create=True)
        if fd is not None:
            break
        # Query an existing owner; if it dies during bootstrap, retry OS admission.
        status = current_status(config)
        if status["process"] not in {"OWNER_PRESENT_UNRESPONSIVE", "STOPPED"}:
            return status
        if time.monotonic() >= deadline:
            return status
        time.sleep(0.02)
    result_read, result_write = os.pipe()
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "nse_v2.cli", "_run", *child_arguments(config),
             "--lock-fd", str(fd), "--result-fd", str(result_write)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            pass_fds=(fd, result_write), start_new_session=True,
            env={"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1",
                 "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                 **{name: os.environ[name] for name in ("DHAN_CLIENT_ID", "DHAN_ACCESS_TOKEN")
                    if name in os.environ}},
        )
    except BaseException:
        os.close(result_read)
        raise
    finally:
        os.close(fd)  # Do NOT LOCK_UN: child shares this open-file description.
        os.close(result_write)
    try:
        if select.select([result_read], [], [], 3)[0]:
            payload = os.read(result_read, 4096)
            if payload:
                result = json.loads(payload)
                if result.get("error"):
                    process.wait(timeout=3)
                    raise FoundationError(result["error"])
    finally:
        os.close(result_read)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if process.poll() is not None:
            status = current_status(config)
            raise FoundationError(status.get("last_error") or "SUPERVISOR_BOOT_FAILED; see rotating log")
        status = current_status(config)
        if status["process"] == "ALIVE" and status["lifecycle"] not in {"BOOTING", "RECOVERING"}:
            return status
        time.sleep(0.02)
    return current_status(config)


def stop(config: Config) -> dict:
    if not owner_present(config):
        if _systemd_managed(config):
            subprocess.run(["systemctl", "stop", "nse-v2.service"], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return current_status(config)
    reply = request(config, "stop")
    # For the installed service, systemd is the process owner and already
    # has the bounded stop timeout.  Let it observe process exit directly;
    # polling the application socket races with the supervisor closing that
    # socket during provider shutdown and can report a false STOP_TIMEOUT.
    if _systemd_managed(config):
        subprocess.run(["systemctl", "stop", "nse-v2.service"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return current_status(config)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        status = current_status(config)
        if status["process"] == "STOPPED":
            if _systemd_managed(config):
                subprocess.run(["systemctl", "stop", "nse-v2.service"], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return status
        if status.get("pid") not in (None, reply["pid"]):
            raise FoundationError("OWNER_CHANGED_DURING_STOP; inspect current status")
        time.sleep(0.02)
    raise FoundationError("STOP_TIMEOUT; owner remains active")


def control(config: Config, action: str) -> dict:
    if not owner_present(config):
        raise FoundationError("ENGINE_NOT_RUNNING")
    return request(config, action)


def _systemd_managed(config: Config) -> bool:
    return (config.state_dir == Path("/var/lib/nse-v2") and
            shutil.which("systemctl") is not None and
            Path("/etc/systemd/system/nse-v2.service").exists())


def run_ml(args) -> int:
    """Run bounded offline local-quant maintenance; never opens runtime SQLite."""
    from .local_quant import (SPLIT_BOUNDARIES, LocalQuantProvider, evaluate_model,
                              build_dataset, load_artifact, train_model)

    artifact = args.artifact
    if args.ml_command == "status":
        provider = LocalQuantProvider(artifact)
        result = {
            "provider": provider.name,
            "model": provider.model,
            "artifact": str(artifact),
            "ready": provider.ready,
            "artifact_sha256": provider.artifact_hash,
            "error": provider.error_code,
            "edge_proven": None if not provider.model_data else provider.model_data.get("edge_proven", False),
            "paper_auto_approved": provider.paper_auto_approved,
        }
    elif args.ml_command == "train":
        dataset_report = build_dataset(args.input_dir, args.dataset, args.data_report)
        result = train_model(args.dataset, artifact, args.report)
        result["dataset"] = {"rows": dataset_report["rows"], "symbols": dataset_report["symbols"]}
    else:
        model, digest = load_artifact(artifact)
        bounds = SPLIT_BOUNDARIES[args.split]
        result = {"artifact_sha256": digest, "split": args.split,
                  "metrics": evaluate_model(args.dataset, model, bounds)}
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="NSE Engine V2: local quant intelligence over read-only Dhan data with deterministic PAPER execution; real broker orders disabled"
    )
    sub = result.add_subparsers(dest="command", required=True, metavar="{start,status,stop,restart,halt,resume,auth,doctor,logs,mode,research,ml}")
    for name in ("start", "status", "stop", "restart", "halt", "resume", "auth", "doctor", "logs", "mode", "research", "_run", "_service-run"):
        command = sub.add_parser(name)
        command.add_argument("--state-dir", type=Path, default=Config.default_dir())
        command.add_argument("--json", action="store_true", help="Machine-readable status")
        for field in fields(Config):
            if field.name == "state_dir":
                continue
            option = "--" + field.name.replace("_", "-")
            if isinstance(field.default, bool):
                command.add_argument(option, action="store_true", help=argparse.SUPPRESS)
            elif field.name == "universe":
                command.add_argument(option, type=lambda value: tuple(x for x in value.split(",") if x),
                                     default=field.default, help=argparse.SUPPRESS)
            elif field.name == "db_max_pages":
                command.add_argument(option, type=int, default=field.default, help=argparse.SUPPRESS)
            else:
                command.add_argument(option, type=type(field.default), default=field.default, help=argparse.SUPPRESS)
        if name == "_run":
            command.add_argument("--lock-fd", type=int, required=True)
            command.add_argument("--result-fd", type=int, required=True)
        if name == "auth":
            command.add_argument("provider", choices=("dhan",))
    ml = sub.add_parser("ml", help="offline local quant dataset/model maintenance")
    ml_sub = ml.add_subparsers(dest="ml_command", required=True)
    defaults = {
        "artifact": Path("/var/lib/nse-v2/models/local-quant-ridge-v1.json"),
        "dataset": Path("/var/lib/nse-v2/ml-data/local-quant-dataset.jsonl.gz"),
        "data_report": Path("/var/lib/nse-v2/ml-data/local-quant-data-report.json"),
        "report": Path("/var/lib/nse-v2/models/local-quant-report.json"),
    }
    status = ml_sub.add_parser("status", help="validate the approved local model artifact")
    status.add_argument("--artifact", type=Path, default=defaults["artifact"])
    train = ml_sub.add_parser("train", help="build point-in-time data and train the baseline")
    train.add_argument("--input-dir", type=Path, required=True)
    train.add_argument("--dataset", type=Path, default=defaults["dataset"])
    train.add_argument("--data-report", type=Path, default=defaults["data_report"])
    train.add_argument("--artifact", type=Path, default=defaults["artifact"])
    train.add_argument("--report", type=Path, default=defaults["report"])
    evaluate = ml_sub.add_parser("evaluate", help="evaluate an immutable artifact on one sealed split")
    evaluate.add_argument("--dataset", type=Path, default=defaults["dataset"])
    evaluate.add_argument("--artifact", type=Path, default=defaults["artifact"])
    evaluate.add_argument("--split", choices=("validation", "final_test"), default="final_test")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "ml":
            return run_ml(args)
        config = Config(**{f.name: getattr(args, f.name) for f in fields(Config)})
        if args.command == "doctor":
            result = run_doctor(config)
            print(json.dumps(result, sort_keys=True) if args.json else "\n".join(f"{k.upper()}={v}" for k, v in result.items()))
            return 1 if result["critical_failure"] else 0
        if args.command == "mode":
            result = {"mode": config.operation_mode, "intelligence_mode": config.intelligence_mode,
                      "auto_entry": "BLOCKED", "reason": "NO_VALID_ALPHA_RELEASE"}
            print(json.dumps(result, sort_keys=True) if args.json else "\n".join(f"{k.upper()}={v}" for k, v in result.items()))
            return 0
        if args.command == "research":
            result = {"research_program_complete": True, "research_program_result": "NO_PROVEN_EDGE",
                      "edge_proven": False, "sealed_unseal_count": 0,
                      "status_path": str(config.research_status_path)}
            if config.research_status_path.is_file():
                try:
                    result.update(json.loads(config.research_status_path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    result["status_error"] = "MALFORMED_RESEARCH_STATUS"
            print(json.dumps(result, sort_keys=True) if args.json else "\n".join(f"{k.upper()}={v}" for k, v in result.items()))
            return 0
        if args.command == "logs":
            path = config.state_dir / "supervisor.log"
            if path.is_file():
                print("".join(path.read_text(encoding="utf-8", errors="replace").splitlines(True)[-100:]), end="")
            return 0
        if args.command == "_run":
            try:
                fcntl.flock(args.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                run_supervisor(config, args.lock_fd, args.result_fd)
            finally:
                os.close(args.lock_fd)
            return 0
        if args.command == "_service-run":
            config.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = acquire_owner(config, create=True)
            if fd is None:
                return 0
            try:
                run_supervisor(config, fd, None)
            finally:
                os.close(fd)
            return 0
        if args.command == "auth":
            save_interactive()
            print("DHAN AUTH READY")
            return 0
        if args.command == "restart":
            stop(config)
            status = start(config)
        elif args.command in {"halt", "resume"}:
            status = control(config, args.command)
        else:
            status = {"start": start, "status": current_status, "stop": stop}[args.command](config)
        print(json.dumps(status) if args.json else render(status))
        return 0 if status["database"] != "ERROR" else 1
    except (FoundationError, sqlite3.Error, OSError, ValueError) as exc:
        message = str(exc)[:512]
        if args.command == "_run":
            try:
                os.write(args.result_fd, json.dumps({"error": message}).encode())
                os.close(args.result_fd)
            except OSError:
                pass
            return 1
        print(json.dumps({"error": message, "healthy": False}) if args.json else f"ERROR: {message}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
