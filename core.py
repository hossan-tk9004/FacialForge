"""Subscription-only Codex app-server image probe. No Blender or API SDK dependency."""

import base64
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from datetime import datetime, timezone


VERSION = "0.36.0"
AUTO_MODELS = {
    "REFERENCE_IMAGE": ("gpt-6.2-sol", "medium"),
    "MODEL_EDIT": ("gpt-6.2-astra", "high"),
}
MODEL_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "minimal", "none")
model_catalogs = {}
modeling_route = "codex"
workspace_model_source = None
PROMPT = "白い背景に、小さな赤いロボットが青い花を持っているイラスト。文字は入れない。"
INSTRUCTIONS = """This is an image-generation capability test launched by a Blender add-on.
Use ONLY the built-in OpenAI image generation tool under the signed-in ChatGPT plan.
Do not use paid API keys, cloud generation services, external tools, HTTP requests, shell,
Python drawing, Blender renders, downloaded stock images, SVG, or existing images as substitutes.
Generate exactly one image. If the built-in image generation tool is unavailable or fails,
stop and explain the reason honestly. Do not install anything or change settings.
The host will receive the imageGeneration event and save/display the image automatically.
Do not claim success unless the actual image-generation tool completed.
"""


def choose_model(selection_mode, stage, manual_model="gpt-6.2-sol", manual_effort="medium"):
    route = workspace_model_source or ("codex" if stage == "REFERENCE_IMAGE" else modeling_route)
    rows = model_catalogs.get(route, ())
    if workspace_model_source and not rows:
        raise ValueError('モデル一覧を利用できません。Facial Forgeを再読み込みしてください')
    if selection_mode == "AUTO":
        fallback, effort = AUTO_MODELS[stage]
        family = fallback.rsplit("-", 1)[1]
        candidates = []
        for row in rows:
            match = re.fullmatch(r"gpt-(\d+(?:\.\d+)*)-" + family, row["model"])
            if match and (not workspace_model_source or not row["efforts"] or effort in row["efforts"]):
                version = tuple(map(int, match[1].split(".")))
                supported = row["efforts"]
                candidates.append((not supported or effort in supported, version, row["model"], row))
        if candidates:
            preferred, _, model, row = max(candidates, key=lambda item: item[:3])
            if not preferred:
                supported = row["efforts"]
                default = row.get("defaultEffort")
                effort = default if default in supported else supported[0]
            return model, effort
        if workspace_model_source:
            raise ValueError(f'{family} / {effort} を利用できません。手動でモデルを指定してください')
        return fallback, effort
    if selection_mode != "MANUAL" or not manual_model or manual_effort not in MODEL_EFFORTS:
        raise ValueError("Invalid model selection")
    if rows:
        row = next((row for row in rows if row["model"] == manual_model), None)
        if row is None:
            raise ValueError(f"この実行経路で選択できないモデルです: {manual_model} ({route})")
        if row["efforts"] and manual_effort not in row["efforts"]:
            raise ValueError(f"このモデルでは選べない推論設定です: {manual_model} / {manual_effort}")
    return manual_model, manual_effort


def catalog_rows(rows, route):
    """Normalize the signed-in service's picker data for the workspace."""
    result = {}
    for row in rows:
        model = row.get("slug") if route == "loopcut" else row.get("model") or row.get("id")
        if not isinstance(model, str) or not model:
            continue
        levels = row.get("efforts") or [] if route == "loopcut" else [
            effort.get("reasoningEffort") for effort in row.get("supportedReasoningEfforts") or []]
        result[model] = dict(model=model, displayName=row.get("displayName") or row.get("display_name") or model,
                             efforts=[level for level in levels if level in MODEL_EFFORTS],
                             defaultEffort=row.get("defaultReasoningEffort"))
    return list(result.values())


def target_image_path(folder, angle):
    # Accept the user's existing left45/right90 names without renaming source data.
    root = Path(folder).resolve()
    candidates = [root / (stem + ".png") for stem in dict.fromkeys((angle, angle.replace("_", "")))]
    found = [p for p in candidates if p.is_file()]
    if len(found) > 1:
        raise ValueError(f"対象Neutralの候補が複数あります。取り違えを避けるため整理してください: {angle}")
    if not found:
        raise ValueError(f"対象キャラクターのNeutral画像がありません: {root / (angle + '.png')}")
    return found[0]


def reference_request(dataset_root, target_neutral_dir, pose_id, angle, note=""):
    root = Path(dataset_root).resolve()
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if angle not in manifest["angle_order"]:
        raise ValueError("Unknown camera angle")
    entries = {p["pose_id"]: p for p in manifest["poses"]}
    if pose_id not in entries:
        raise ValueError("Pose is not in the source manifest")
    images = []
    for key, role in (("Neutral", "MetaHuman Neutral: source identity; use only as baseline to understand expression changes"),
                      (pose_id, "MetaHuman expression: transfer its facial action, not this person's identity, skin, or hair")):
        record_path = (root / entries[key]["record"]).resolve()
        if not record_path.is_relative_to(root):
            raise ValueError("Manifest record leaves dataset")
        record = json.loads(record_path.read_text(encoding="utf-8"))
        image = next(i for i in record["images"] if i["angle"] == angle)
        path = (root / image["path"]).resolve(strict=True)
        if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != image["sha256"]:
            raise ValueError("Source reference path or hash does not match the dataset")
        images.append({"role": role, "path": str(path)})
    target = target_image_path(target_neutral_dir, angle)
    images.append({"role": "Target character Neutral: edit THIS character, preserve its identity, proportions, style and camera", "path": str(target)})
    pose_record = json.loads((root / entries[pose_id]["record"]).read_text(encoding="utf-8"))
    active = {k: v for k, v in pose_record["arkit_coefficients"].items() if v}
    prompt = (
        f"画像3の対象キャラクターを編集してください。画像1から画像2への表情変化だけを移してください。"
        f"表情ID={pose_id}、入力係数={json.dumps(active)}、アングル={angle}。"
        "左右はキャラクター本人基準。画像3の顔立ち、頭部の向き、カメラ、画角、髪、材質、背景を維持し、"
        "表情に必要な部位だけを変更してください。MetaHumanの顔立ちや髪を転写しないでください。"
        "比較シートや文字を加えず、指定した1方向の画像を1枚だけ出力してください。"
    )
    if pose_id == "mouthClose":
        prompt += "この参照セットのmouthClose単体はNeutral相当なので、存在しない可視変形を足さないでください。"
    if note.strip():
        prompt += "\nユーザー補足: " + note.strip()
    return images, prompt


def current_regeneration_request(dataset_root, neutral_dir, pose, angle, feedback='', note='', previous=None):
    """Fresh references from current Neutral; never inspect or compare an old Neutral."""
    refs,prompt=reference_request(dataset_root,neutral_dir,pose,angle,note)
    if feedback.strip():
        prompt+='\n今回の再生成指示:\n'+feedback.strip()
    previous=previous or {}
    lineage={'revision':int(previous.get('revision',0))+1,'uses_current_neutral':True,
             'parent_report':previous.get('report',''),'feedback':feedback.strip(),
             'base_reference_count':3,'base_prompt':prompt}
    return refs,prompt,lineage


def regeneration_request(parent_report_path, feedback):
    """Edit one immutable image revision, preserving its original reference snapshots."""
    if not feedback.strip():
        raise ValueError("修正指示を入力してください")
    report_path = Path(parent_report_path).resolve(strict=True)
    parent = json.loads(report_path.read_text(encoding="utf-8"))
    if not parent.get("image_saved") or not parent.get("generation_event_seen"):
        raise ValueError("再生成元に実際の画像生成結果がありません")
    image_path = Path(parent["image_path"]).resolve(strict=True)
    if image_path.parent != report_path.parent or hashlib.sha256(image_path.read_bytes()).hexdigest() != parent["image_sha256"]:
        raise ValueError("再生成元画像の保存先またはハッシュが一致しません")
    previous = parent.get("regeneration") or {}
    count = previous.get("base_reference_count", len(parent.get("references", [])))
    if not isinstance(count, int) or count < 0 or count > len(parent.get("references", [])):
        raise ValueError("再生成元の参照画像数が不正です")
    references = []
    for item in parent.get("references", [])[:count]:
        snapshot = Path(item["snapshot"]).resolve(strict=True)
        if not snapshot.is_relative_to(report_path.parent / "inputs"):
            raise ValueError("再生成元の入力画像が保存先の外にあります")
        if hashlib.sha256(snapshot.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("元の参照画像が変更されています")
        references.append({"role": item["role"], "path": str(snapshot), "expected_sha256": item["sha256"]})
    references.append({"role": "Previous generated image: EDIT THIS IMAGE using only the new feedback; preserve its other features and expression", "path": str(image_path), "expected_sha256": parent["image_sha256"]})
    base_prompt = previous.get("base_prompt", parent["prompt"])
    history = [*previous.get("feedback_history", []), feedback.strip()]
    revision = previous.get("revision", 0) + 1
    lineage = {
        "parent_report": str(report_path), "parent_report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
        "parent_image": str(image_path), "parent_image_sha256": parent["image_sha256"],
        "original_report": previous.get("original_report", str(report_path)),
        "base_prompt": base_prompt, "base_reference_count": count,
        "feedback": feedback.strip(), "feedback_history": history, "revision": revision,
    }
    prompt = (
        f"これは既存の生成画像の修正です。画像{count + 1}を編集対象にしてください。"
        "新規に表情やキャラクターを作り直さず、今回の修正指示に関係する部分だけを変更してください。"
        "カメラ、画角、顔の向き、顔立ち、背景、材質、修正対象外の目・眉・口・顎を維持してください。"
        "出力は同じアングルの画像1枚だけ。比較シートや文字は追加しないでください。\n"
        "元の生成条件（継続して守る条件）:\n" + base_prompt +
        "\n今回の修正指示:\n" + feedback.strip()
    )
    return references, prompt, lineage, parent.get("context") or {}


def saved_image_reports(root):
    """Newest means generation time, never the last time an older version was viewed."""
    reports = []
    for path in Path(root).rglob("report.json"):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if report.get('workspace_raw_output') or not report.get("image_saved") or not report.get("generation_event_seen"):
            continue
        try:
            timestamp = datetime.fromisoformat(report.get("started_at_utc", "").replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError):
            timestamp = 0
        reports.append((timestamp, path, report))
    return [(path, report) for _, path, report in sorted(reports, key=lambda item: (item[0], str(item[1])), reverse=True)]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def locate_codex():
    windows = sys.platform == "win32"
    name = "codex.exe" if windows else "codex"
    if windows:
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            package = subprocess.run(
                [str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                 "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            for folder in package.stdout.splitlines():
                binary = Path(folder.strip()) / "app/resources" / name
                if binary.is_absolute() and binary.is_file():
                    return str(binary)
        except (OSError, subprocess.TimeoutExpired):
            pass
    directories = [Path(entry.strip('"')) for entry in os.get_exec_path()]
    if sys.platform == "darwin":
        directories += [Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path.home() / ".local/bin"]
    # Search absolute paths explicitly. Windows executable search can otherwise include CWD.
    for directory in directories:
        if directory.is_absolute():
            found = shutil.which(str(directory / name))
            if found:
                return found
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if not windows or not Path(local_app_data).is_absolute():
        return ""
    base = Path(local_app_data) / "OpenAI/Codex/bin"
    binaries = sorted((p for p in base.glob("*/codex.exe") if p.is_file()),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    return str(binaries[0]) if binaries else ""


def command(binary):
    overrides = {
        "model_provider": "openai", "forced_login_method": "chatgpt",
        "web_search": "disabled", "project_doc_max_bytes": 0,
        "notify": [], "skills.include_instructions": False,
        "features.image_generation": True,
    }
    for name in ("shell_tool", "unified_exec", "plugins", "apps", "hooks", "multi_agent",
                 "memories", "browser_use", "computer_use", "tool_suggest"):
        overrides[f"features.{name}"] = False
    # Disable configured external MCP servers by name; never log their settings or credentials.
    config_file = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "config.toml"
    if config_file.is_file():
        with config_file.open("rb") as stream:
            configured = tomllib.load(stream)
        for name in configured.get("mcp_servers", {}):
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                raise ValueError("An external MCP server name cannot be safely disabled by this probe")
            overrides[f"mcp_servers.{name}.enabled"] = False
    args = [str(binary), "app-server", "--stdio"]
    for key, value in overrides.items():
        args.extend(["-c", f"{key}={json.dumps(value, ensure_ascii=False)}"])
    return args


def clean_environment():
    env = dict(os.environ)
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE",
                "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"):
        env.pop(key, None)
    return env


def image_bytes(item):
    """Only accept pixels returned by a real imageGeneration item, never scan folders."""
    path = item.get("savedPath")
    if path and Path(path).is_file():
        data = Path(path).read_bytes()
    else:
        result = item.get("result") or ""
        if result.startswith("data:image/") and ";base64," in result:
            result = result.split(";base64,", 1)[1]
        if len(result) > 48_000_000:
            raise ValueError("Image payload exceeds probe limit")
        try:
            data = base64.b64decode(result, validate=True)
        except Exception as exc:
            raise ValueError("Image event has no readable savedPath or valid image payload") from exc
    if len(data) > 36_000_000:
        raise ValueError("Image exceeds probe limit")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return data, ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, ".webp"
    raise ValueError("Returned bytes are not a PNG/JPEG/WebP image")


class Probe:
    def __init__(self, binary, output_root, model="gpt-6.1-sol", prompt=PROMPT, timeout=900,
                 effort="medium", mode="generate", references=None, context=None, regeneration=None,
                 catalog_checked=False):
        self.binary = str(binary)
        self.model = model.strip()
        self.prompt = prompt
        self.effort = effort
        self.mode = mode
        self.catalog_checked = catalog_checked
        self.references = references or []
        self.regeneration = regeneration
        self.timeout = timeout
        self.cancel = threading.Event()
        self.updates = queue.Queue()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        import uuid
        self.folder = Path(output_root).resolve() / f"{stamp}_{uuid.uuid4().hex[:8]}"
        self.report = {
            "probe_version": VERSION, "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "route": "dedicated_codex_app_server_from_blender_not_loopcut_chat",
            "requested_model": self.model or "configured default", "effort": effort,
            "operation": mode, "context": context or {},
            "prompt": prompt, "status": "starting", "generation_event_seen": False,
            "image_saved": False, "blender_displayed": False,
            "billing_requirement": "ChatGPT account only; API-key accounts refused",
            "scope": "Dedicated Codex route. Reference quality and native Loopcut chat integration require separate evaluation.",
        }
        if regeneration:
            self.report["regeneration"] = regeneration
            self.report["review_state"] = "pending"
        self.process = None
        self.inbox = queue.Queue()
        self.counter = 0

    def update(self, status, **values):
        self.report.update(status=status, **values)
        try:
            write_json(self.folder / "report.json", self.report)
        except OSError as exc:
            self.report["report_write_error"] = str(exc)
        self.updates.put(dict(self.report))

    def stop(self):
        self.cancel.set()

    def model_catalog(self):
        catalog = []
        cursor = None
        for _ in range(20):
            args = {"limit": 100, "includeHidden": False}
            if cursor:
                args["cursor"] = cursor
            result = self.rpc("model/list", args)
            for model in result.get("data", []):
                catalog.append({key: model.get(key) for key in (
                    "id", "model", "displayName", "defaultReasoningEffort",
                    "supportedReasoningEfforts", "inputModalities")})
            cursor = result.get("nextCursor")
            if not cursor:
                break
        write_json(self.folder / "models.json", catalog)
        self.report["available_models"] = catalog
        return catalog

    def input_items(self):
        items = []
        records = []
        for index, reference in enumerate(self.references, 1):
            source = Path(reference["path"]).resolve(strict=True)
            data = source.read_bytes()
            if reference.get("expected_sha256") and hashlib.sha256(data).hexdigest() != reference["expected_sha256"]:
                raise ValueError("再生成元の画像が準備後に変更されました")
            # Reject non-image inputs before they reach inference.
            if not (data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff") or
                    (data[:4] == b"RIFF" and data[8:12] == b"WEBP")):
                raise ValueError(f"Unsupported reference image: {source.name}")
            if len(data) > 36_000_000:
                raise ValueError("Reference image exceeds probe limit")
            snapshot = self.folder / "inputs" / f"{index:02d}{source.suffix.lower()}"
            snapshot.parent.mkdir(exist_ok=True)
            snapshot.write_bytes(data)
            items.extend([{"type": "text", "text": f"Image {index}: {reference['role']}"},
                          {"type": "localImage", "path": str(snapshot)}])
            records.append({"role": reference["role"], "source": str(source), "snapshot": str(snapshot),
                            "sha256": hashlib.sha256(data).hexdigest()})
        self.report["references"] = records
        items.append({"type": "text", "text": "Generate exactly one image with the built-in OpenAI image generation tool. Use the attached images according to their roles.\n" + self.prompt})
        return items

    def send(self, method, params):
        self.counter += 1
        self._write({"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params})
        return self.counter

    def _write(self, message):
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _read_stdout(self):
        try:
            for line in self.process.stdout:
                try:
                    self.inbox.put(json.loads(line))
                except json.JSONDecodeError:
                    continue
        finally:
            self.inbox.put(None)

    def next_message(self, deadline):
        while time.monotonic() < deadline:
            if self.cancel.is_set():
                raise InterruptedError("Cancelled by user")
            try:
                message = self.inbox.get(timeout=0.2)
            except queue.Empty:
                continue
            if message is None:
                raise RuntimeError("Codex app-server exited; check stderr.log")
            return message
        raise TimeoutError("Probe timed out")

    def rpc(self, method, params):
        request_id = self.send(method, params)
        return self.wait_reply(request_id, method, 60)

    def wait_reply(self, request_id, method, seconds):
        deadline = time.monotonic() + seconds
        while True:
            msg = self.next_message(deadline)
            if msg.get("id") == request_id and "method" not in msg:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error'].get('message', 'RPC error')}")
                return msg.get("result") or {}
            self.handle(msg)

    def handle(self, msg):
        method, params = msg.get("method", ""), msg.get("params") or {}
        # Reject all agent-requested approvals and dynamic calls; no paid-service fallback.
        if "id" in msg and method:
            if method == "item/commandExecution/requestApproval":
                result = {"decision": "decline"}
            elif method == "item/fileChange/requestApproval":
                result = {"decision": "decline"}
            elif method == "item/tool/call":
                result = {"success": False, "contentItems": [{"type": "inputText", "text": "External tools are disabled in this probe."}]}
            elif method == "item/tool/requestUserInput":
                result = {"answers": {}}
            elif method == "mcpServer/elicitation/request":
                result = {"action": "decline", "content": None}
            else:
                self._write({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "Not supported by this probe"}})
                return
            self._write({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        if method in ("item/started", "item/completed"):
            item = params.get("item") or {}
            kind = item.get("type")
            # Whitelist event metadata; do not persist raw base64, auth, email, or conversation data.
            event = {"method": method, "type": kind, "id": item.get("id"), "status": item.get("status")}
            with (self.folder / "events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")
            if kind == "imageGeneration":
                self.report["generation_event_seen"] = True
                self.report["generation_status"] = item.get("status")
                if method == "item/started":
                    self.update("generating")
                elif item.get("failure"):
                    self.report["generation_failure"] = item["failure"]
                elif item.get("status") == "completed":
                    data, extension = image_bytes(item)
                    image_path = self.folder / ("generated" + extension)
                    image_path.write_bytes(data)
                    self.update("image_saved", image_saved=True, image_path=str(image_path),
                                image_sha256=hashlib.sha256(data).hexdigest(), generation_item_id=item.get("id"))
            elif kind == "agentMessage" and method == "item/completed":
                text = item.get("text") or ""
                with (self.folder / "response.txt").open("a", encoding="utf-8") as stream:
                    stream.write(text + "\n")
        elif method == "error":
            self.report["server_error"] = (params.get("error") or {}).get("message", "Unknown error")
        elif method == "turn/completed":
            turn = params.get("turn") or {}
            self.report["turn_status"] = turn.get("status")
            if turn.get("error"):
                self.report["turn_error"] = turn["error"].get("message", str(turn["error"]))
            self.finished = True

    def run(self):
        self.finished = False
        try:
            self.folder.mkdir(parents=True, exist_ok=False)
            inputs = self.input_items() if self.mode == "generate" else []
            write_json(self.folder / "request.json", {"prompt": self.prompt, "instructions": INSTRUCTIONS,
                **({"regeneration": self.regeneration} if self.regeneration else {})})
            self.update("connecting")
            with (self.folder / "stderr.log").open("w", encoding="utf-8") as stderr:
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                self.process = subprocess.Popen(command(self.binary), cwd=self.folder,
                    env=clean_environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=stderr, text=True, encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=flags)
                threading.Thread(target=self._read_stdout, daemon=True).start()
                init = self.rpc("initialize", {"clientInfo": {"name": "FacialForge", "title": "Facial Forge", "version": VERSION},
                    "capabilities": {"experimentalApi": True}})
                self.report["server_version"] = init.get("userAgent", "")
                self._write({"jsonrpc": "2.0", "method": "initialized"})
                account = self.rpc("account/read", {"refreshToken": False}).get("account") or {}
                self.report["auth_type"] = account.get("type", "none")
                self.report["plan_type"] = account.get("planType")
                if account.get("type") != "chatgpt":
                    raise RuntimeError("ChatGPT sign-in is required. API-key or unsigned sessions are not used.")
                self.update("authenticated")
                if self.mode == "catalog":
                    self.model_catalog()
                    self.update("catalog_ready")
                    return
                if not self.catalog_checked:
                    catalog = self.model_catalog()
                    selected = next((m for m in catalog if self.model in (m.get("id"), m.get("model"))), None)
                    if self.model and selected is None:
                        raise RuntimeError(f"Requested model is not available: {self.model}. No automatic fallback.")
                    if selected:
                        efforts = [e["reasoningEffort"] for e in selected.get("supportedReasoningEfforts") or []]
                        if efforts and self.effort not in efforts:
                            raise RuntimeError(f"Requested reasoning effort is not supported: {self.effort}")
                args = {"cwd": str(self.folder), "approvalPolicy": "untrusted", "sandbox": "read-only",
                    "ephemeral": True, "developerInstructions": INSTRUCTIONS,
                    "config": {"model_reasoning_effort": self.effort}}
                if self.model:
                    args["model"] = self.model
                started = self.rpc("thread/start", args)
                self.report["resolved_model"] = started.get("model")
                self.report["resolved_effort"] = started.get("reasoningEffort")
                self.report["model_selection_verified"] = started.get("model") == self.model if self.model else None
                self.report["effort_selection_verified"] = started.get("reasoningEffort") == self.effort if started.get("reasoningEffort") else None
                self.report["thread_start_settings"] = {"model": self.model, "model_reasoning_effort": self.effort}
                if self.model and started.get("model") != self.model:
                    raise RuntimeError("Server resolved a different model; stopping instead of silently switching")
                if self.report["effort_selection_verified"] is False:
                    raise RuntimeError("Server resolved a different reasoning effort")
                thread_id = started["thread"]["id"]
                self.report["thread_id"] = thread_id
                if self.mode == "model_check":
                    self.update("model_verified")
                    return
                self.update("requesting_generation")
                self.report["turn_start_settings"] = {"model": self.model, "effort": self.effort}
                turn_args = {"threadId": thread_id, "effort": self.effort, "input": inputs}
                if self.model:
                    turn_args["model"] = self.model
                self.rpc("turn/start", turn_args)
                deadline = time.monotonic() + self.timeout
                while not self.finished:
                    self.handle(self.next_message(deadline))
                if self.report.get("image_saved") and self.report.get("turn_status") == "completed":
                    self.update("ready_to_display")
                else:
                    self.update("no_image", error=self.report.get("turn_error") or self.report.get("server_error") or
                        "No completed image-generation output. See response.txt and events.jsonl; this does not prove every other route is unsupported.")
        except InterruptedError as exc:
            self.update("cancelled", error=str(exc))
        except Exception as exc:
            self.update("error", error=str(exc))
        finally:
            if self.process:
                if self.process.poll() is None:
                    self.process.terminate()
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
                for pipe in (self.process.stdin, self.process.stdout):
                    if pipe:
                        pipe.close()
