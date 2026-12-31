"""Local exchange for one FacialForge Dot image generation run."""

import json
from pathlib import Path
from shutil import copyfile
import sys
from datetime import datetime, timezone
from uuid import UUID, uuid4
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def run_folder(root, run):
    if not isinstance(run, str) or UUID(run).hex != run:
        raise ValueError("Invalid Dot run")
    return Path(root) / "dot-jobs" / run


def write(path, data):
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def cancelled(folder, pose):
    path = folder / "cancel.request.json"
    if not path.exists():
        return False
    request = read(path)
    return request["run"] == folder.name and (request["all"] or pose in request["poses"])


STAGES = {
    "submitted": "Dotへ依頼済み",
    "started": "Dotで生成を開始",
    "login_required": "内蔵ブラウザーへのログインが必要",
    "quota_exhausted": "Dotの利用上限に達しました",
    "failed": "Dotの実行が中断しました",
}


def record_status(folder, stage, detail=""):
    if stage not in STAGES:
        raise ValueError("Unknown Dot status")
    write(folder / "status.json", dict(run=folder.name, stage=stage, detail=detail[:500],
                                     id=uuid4().hex, at=datetime.now(timezone.utc).isoformat()))
    notify(folder)


def powershell_command(arguments):
    return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in arguments)


def export(runtime, items, run):
    folder = run_folder(runtime.store.root, run)
    folder.mkdir(parents=True)
    worker = Path(__file__).resolve()
    import bpy
    command = [bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code",
               "1", "--python", str(worker), "--", str(folder)]
    requests = []
    for index, item in enumerate(items):
        name = f"{run}-{index:04d}"
        directory = folder / name
        directory.mkdir()
        if item["kind"] == "tile":
            refs, prompt = runtime.prepare_tile(item, directory)
        else:
            refs, prompt = item["references"], item["prompt"]
        snapshots = []
        for number, ref in enumerate(refs, 1):
            path = Path(ref["path"])
            snapshot = directory / f"reference-{number}{path.suffix}"
            if path.parent != directory:
                copyfile(path, snapshot)
                path = snapshot
            snapshots.append({**ref, "path": str(path)})
        item.update(dot_id=name,prompt=prompt)
        powershell = powershell_command([*command, name])
        requests.append(dict(id=name, pose=item["pose"], angles=item["angles"], kind=item["kind"],
                             prompt=prompt, references=snapshots, output=str(directory / "source.png"),
                             publish=powershell))
    write(folder / "request.json", {"run": run, "requests": requests})
    (folder / "Dot-request.txt").write_text(
        f"FacialForge run {run}\n"
        "Use Dot's own ImageGen, one generation per request in request.json, in order. "
        "Read the supplied references and prompt. Save each result as a PNG at output. "
        "Before each generation and before publishing, read cancel.request.json if present. "
        "If all is true or the pose is listed, skip that request. For a finished image, "
        "run its fixed publish command in PowerShell on the connected PC. Do not delegate generation to "
        "Codex or ChatGPT. Report any errors and continue with the remaining requests.\n"
        f"Read request.json from: {folder / 'request.json'}\n"
        "Before the first generation run this PowerShell command on the connected PC:\n"
        + powershell_command([*command, "--status", "started"]) + "\n"
        "When finished or stopped, after all publish commands have returned, run:\n"
        + powershell_command([*command, "--finish"]) + "\n"
        "If quota or another fatal error "
        "halts the run, keep completed images, leave finished.json unwritten, and execute "
        "the matching command below with a short error (no account data). On resume, "
        "skip any request whose own status.json is already completed. If the interruption "
        "prevents running the command, show the error and this run ID in your Dot reply.\n" +
        "\n".join(stage + ": " + powershell_command([*command, "--status", stage]) +
                   " 'short reason'" for stage in ("quota_exhausted", "failed")) + "\n", encoding="utf-8")
    return folder


def publish(folder, item_id):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from FacialForge import tile_images

    manifest = read(folder / "request.json")
    if manifest["run"] != folder.name:
        raise ValueError("Request belongs to another run")
    item = next(entry for entry in manifest["requests"] if entry["id"] == item_id)
    directory = folder / item_id
    if cancelled(folder, item["pose"]):
        return
    if (directory / "status.json").exists():
        notify(folder)
        return
    source = directory / "source.png"
    if item["kind"] == "tile":
        tile_images.split(source, directory / "views")
    else:
        views = directory / "views"
        views.mkdir(exist_ok=True)
        tile_images.normalize(source, views / (item["angles"][0] + ".png"))
    if not cancelled(folder, item["pose"]):
        write(directory / "status.json", dict(run=folder.name, id=item_id, pose=item["pose"],
                                             angles=item["angles"], status="completed"))
        notify(folder)


def notify(folder):
    try:
        url = read(folder / "receiver.json")["url"]
        address = urlsplit(url)
        if address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port:
            return
        payload = json.dumps(dict(action="dot_images_ready",run=folder.name)).encode("utf-8")
        request = Request(url, data=payload, headers={"Content-Type":"application/json",
                          "Origin":f"http://{address.netloc}"})
        with urlopen(request, timeout=2):
            pass
    except (OSError,ValueError,KeyError):
        # The status file remains available to the periodic filesystem check.
        pass


if __name__ == "__main__":
    job_path, *arguments = sys.argv[sys.argv.index("--") + 1:]
    if arguments[0] == "--status":
        record_status(Path(job_path), arguments[1], " ".join(arguments[2:]))
    elif arguments[0] == "--finish":
        folder = Path(job_path)
        write(folder / "finished.json", dict(run=folder.name))
        notify(folder)
    else:
        publish(Path(job_path), arguments[0])
