"""The capabilities this role calls, by their commands, and the contract files they leave in the exchange folder.

Only `pull` and `export` with `--json`, and the files an answer names; nothing of a capability's own folder is read. A command
that is not there, refuses or says nothing readable raises `Unavailable` with its code: the step that needed it decides.
"""

from __future__ import annotations

import importlib.resources
import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from engines.flow import facts

TIMEOUT = 600
REVISION = re.compile(r"-r(\d\d)$")


class Unavailable(Exception):
    def __init__(self, pack: str, why: str, code: str, params: dict | None = None):
        super().__init__(f"{pack}: {why}")
        self.pack, self.code, self.params = pack, code, params or {}


def schema(contract: str) -> dict:
    text = importlib.resources.files("ug_protocol") / "contracts" / f"{contract.replace('/', '-')}.schema.json"
    return json.loads(text.read_text(encoding="utf-8"))


def parse(path: Path, contract: str) -> dict:
    """The document of a contract file; a file that does not fit its contract is refused, never read in part."""
    head, _, body = path.read_text(encoding="utf-8").partition("\n")
    try:
        doc = json.loads(body if head.startswith("#") else f"{head}\n{body}")
    except ValueError as e:
        raise Unavailable(path.parent.name, f"{path} is not readable: {e}", "contract_unreadable") from None
    if found := facts.problems(schema(contract), doc):
        raise Unavailable(path.parent.name, f"{path} does not fit {contract}: {'; '.join(map(str, found[:3]))}", "contract_unfit")
    return doc


class Hub:
    def __init__(self, env, root: Path):
        self.env, self.root = dict(env), Path(root)

    def command(self, pack: str) -> list[str]:
        """AMAZON_CONSULT_<PACK>_COMMAND, else openmax-<pack> in the host's bin folder, else on PATH."""
        setting = f"AMAZON_CONSULT_{pack.upper().replace('-', '_')}_COMMAND"
        if said := shlex.split(self.env.get(setting, "")):
            return said
        name = f"openmax-{pack}"
        found = shutil.which(name, path=str(self.root / "bin")) or shutil.which(name, path=self.env.get("PATH"))
        if not found:
            raise Unavailable(pack, f"the command {name} is not on this host (install it, or set {setting})", "command_missing")
        return [found]

    def ask(self, pack: str, *args: str) -> dict:
        """The answer of `<pack> <args> --json`."""
        try:
            got = subprocess.run([*self.command(pack), *args, "--json"], check=False, capture_output=True, text=True, timeout=TIMEOUT,
                                 env={**self.env, "UG_HUB_DIR": str(self.root)})
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unavailable(pack, f"the command did not run to its end: {type(e).__name__}", "command_failed") from None
        try:
            doc = json.loads(got.stdout)
        except ValueError:
            raise Unavailable(pack, f"no JSON came back (exit {got.returncode}): {got.stderr.strip()[-300:]}", "no_json") from None
        if not isinstance(doc, dict):
            raise Unavailable(pack, "the answer is not an object", "no_json")
        if doc.get("ok") is not True:
            raise Unavailable(pack, str(doc.get("error") or f"exit {got.returncode}"), str(doc.get("code") or "command_failed"), doc.get("params"))
        return doc

    def file(self, pack: str, contract: str, *args: str) -> Path:
        """The file `export` names for a contract."""
        files = self.ask(pack, "export", contract, *args).get("files")
        if not files:
            raise Unavailable(pack, f"export of {contract} names no file", "no_file")
        return Path(files[0]["path"])

    def latest(self, contract: str, pack: str, key: str) -> Path | None:
        """The newest file of a partition: the last day, and of that day the last revision."""
        found = []
        for folder in (self.root / "exchange" / contract).glob(f"{pack}.{key}*"):
            rev = REVISION.search(folder.name)
            if folder.name.removesuffix(rev.group(0) if rev else "") == f"{pack}.{key}":
                found += [(p.stem, int(rev.group(1)) if rev else 1, p) for p in folder.glob("*.json")]
        return max(found)[2] if found else None

    def read(self, contract: str, pack: str, key: str) -> dict | None:
        path = self.latest(contract, pack, key)
        return parse(path, contract) if path else None


def put(path: Path, doc) -> Path:
    """`doc` as JSON at `path`, whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def get(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default
