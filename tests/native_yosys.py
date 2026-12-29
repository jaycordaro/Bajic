"""Lets the Yosys that is installed write places as a native build does: files relative to its working
folder, and for a register its declaration before its code. Run with the real command as JSON in
$REAL_YOSYS. If that is a native build, nothing changes."""
import json
import os
import re
import subprocess
import sys

HERE = os.path.realpath(".")


def relative(text):
    """The Python build leaves out the first slash of a path, and can have another name for /tmp."""
    def name(m):
        return m[1] + os.path.relpath(re.sub("^/bajic-tmp/", "/tmp/", "/" + m[2]), HERE)
    return re.sub(r"(^|\|)(?![./])([^|:]+/[^|:]+)(?=:\d)", name, text)


if __name__ == "__main__":
    done = subprocess.run([*json.loads(os.environ["REAL_YOSYS"]), *sys.argv[1:]], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)
    print("\n".join(relative(line) for line in done.stdout.splitlines()))
    for name in os.listdir("."):
        if not name.endswith(".json"):
            continue
        with open(name) as f:
            data = json.load(f)
        for module in data["modules"].values():
            things = [*module["cells"].values(), *module["netnames"].values()]
            for t in things:
                if "src" in t["attributes"]:
                    t["attributes"]["src"] = relative(t["attributes"]["src"])
            declared = {b: n["attributes"]["src"] for n in module["netnames"].values()
                        if "src" in n["attributes"] for b in n["bits"]}
            for c in module["cells"].values():
                src, bit = c["attributes"].get("src", ""), c["connections"].get("Q", [None])[0]
                if src and "|" not in src and bit in declared:
                    c["attributes"]["src"] = f"{declared[bit]}|{src}"
        with open(name, "w") as f:
            json.dump(data, f)
    sys.exit(done.returncode)
