"""Two git worktrees at one HEAD, one uncommitted edit in the receiver. Does the memory store notice?

The case is kyle641320's in anthropics/claude-code#70555, after an example by Dedale-Project. Deterministic, no model.
Run: python <this file> <result.json>   (against the installed inspeximus; needs git)
Results beside this file: release 3.27.0, and inspeximus commit 6f73eeb8, which still calls itself 3.27.0.
"""
import json, os, subprocess, sys, tempfile
import inspeximus
from inspeximus import Inspeximus

OLD = 'def normalize_key(key):\n    return key.strip().lower()\n\n\ndef sibling(key):\n    return key[::-1]\n'


def git(d, *x):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *x], cwd=d, check=True,
                          capture_output=True, encoding="utf-8", errors="replace").stdout.strip()


def case(autocrlf, home):
    t = tempfile.mkdtemp(); a, b = os.path.join(t, "sender"), os.path.join(t, "receiver")
    os.mkdir(a); git(a, "init", "-q"); git(a, "config", "core.autocrlf", autocrlf)
    open(os.path.join(a, "keys.py"), "w", newline="\n").write(OLD)
    git(a, "add", "."); git(a, "commit", "-qm", "x"); git(a, "worktree", "add", "-q", "--detach", b)
    stores = {}
    for name, doc in (("relative path", "keys.py"), ("absolute path", os.path.join(a, "keys.py"))):
        os.chdir(a); m = stores[name] = Inspeximus(path=os.path.join(t, name[:3] + ".json"))
        m.remember("keys are case-insensitive", key="keys::case", source={"doc": doc})
        m.remember("sibling reverses the key", key="keys::sibling", source={"doc": doc})

    def look(name, where):
        os.chdir(where); m = stores[name]
        return {"check_sources": {k: n for k, n in m.check_sources()["counts"].items() if n},
                "recall": {h["text"]: h.get("source_status") for h in m.recall("keys case sibling", k=5, reinforce=False)}}
    views = [(n, w) for n in stores for w in (a, b)]
    out = {"before the edit": {f"{n}, {os.path.basename(w)}": look(n, w) for n, w in views}}
    p = os.path.join(b, "keys.py"); s = open(p, newline="").read(); assert ".lower()" in s
    open(p, "w", newline="").write(s.replace(".lower()", ""))
    out["same HEAD"] = git(a, "rev-parse", "HEAD") == git(b, "rev-parse", "HEAD")
    out["after the edit"] = {f"{n}, {os.path.basename(w)}": look(n, w) for n, w in views}
    os.chdir(home)
    return out


home = os.getcwd(); target = os.path.abspath(sys.argv[1])
r = {"inspeximus": inspeximus.__version__, **{"core.autocrlf=" + c: case(c, home) for c in ("false", "true")}}
json.dump(r, open(target, "w", newline="\n"), indent=1); print(json.dumps(r))
