"""Generate the reviewed Unix-only profile from Podman 6.2.1.

Source: /usr/share/containers/seccomp.json on the Linux Podman machine.
The exact source bytes are checked against DEFAULT_SHA256 before transformation.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

DEFAULT_SHA256 = "039d45b328c334bd5fc58f8cc5c5c6d291676982fd260307a103358d1bfc807a"


def prepare_profile(raw: bytes) -> dict:
    if hashlib.sha256(raw).hexdigest() != DEFAULT_SHA256:
        raise ValueError("Unreviewed Podman default seccomp profile.")
    profile = json.loads(raw)
    if profile["defaultAction"] != "SCMP_ACT_ERRNO" or profile.get("defaultErrnoRet", 0) == 0:
        raise ValueError("Seccomp default must deny syscalls.")
    excluded = {"socket", "socketpair", "socketcall"}
    rules = []
    for rule in profile["syscalls"]:
        names = [name for name in rule["names"] if name not in excluded]
        if names:
            rules.append(dict(rule, names=names))
    # Redundant socket errno rules conflict with libseccomp when socket allows
    # become conditional. The unchanged default deny covers those calls.
    rules.append(
        {
            "names": ["socket"],
            "action": "SCMP_ACT_ALLOW",
            "args": [{"index": 0, "value": 1, "op": "SCMP_CMP_EQ"}],
        }
    )
    profile["syscalls"] = rules
    # The image is amd64-only. Do not admit compatibility ABIs where socketcall
    # multiplexes arguments and cannot enforce the same address-family gate.
    profile.pop("archMap", None)
    profile["architectures"] = ["SCMP_ARCH_X86_64"]
    return profile


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    profile = prepare_profile(sys.stdin.buffer.read())
    args.output.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
