"""Push build_repo/ sources to the OCI DevOps code repository.

Clones the code repo into a temporary directory, copies build_repo/ over it,
commits and pushes. No git state is kept in build_repo/.

Requires an auth token (Customer secret key) in OCI_AUTH_TOKEN. The git user
name for OCI Code Repositories is "<idcs-user>/Default/<email>".

Usage:
  OCI_AUTH_TOKEN=<token> python push_repo.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

GIT_USER = os.environ.get("DEVOPS_GIT_USER", "lvareka/Default/lvareka@yahoo.com")
TOKEN = os.environ.get("OCI_AUTH_TOKEN")

HERE = Path(__file__).resolve().parent
BUILD_REPO = HERE / "build_repo"
REPO_URL = (
    "devops.scmservice.eu-frankfurt-1.oci.oraclecloud.com"
    "/namespaces/frlhgky6byd1/projects/ner-serving/repositories/ner-serving-repo"
)


def run(args, cwd=None, redact=()):
    """Run a git command; return (rc, combined output) with secrets redacted."""
    out = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    text = ((out.stdout or "") + (out.stderr or "")).strip()
    for r in redact:
        text = text.replace(r, "***")
    return out.returncode, text


def main():
    if not TOKEN:
        sys.exit("Set OCI_AUTH_TOKEN (Customer secret key auth token) first.")

    url = f"https://{quote(GIT_USER, safe='')}:{quote(TOKEN, safe='')}@{REPO_URL}"
    redact = (quote(TOKEN, safe=""), TOKEN)

    # Clone into a temp dir so build_repo/ itself never carries git state.
    with tempfile.TemporaryDirectory() as tmp:
        rc, txt = run(["git", "clone", url, tmp], redact=redact)
        if rc != 0:
            # Brand-new repository: clone of an empty repo fails; start history.
            run(["git", "init", "-b", "main"], cwd=tmp)
            run(["git", "remote", "add", "origin", url], cwd=tmp, redact=redact)

        # Never ship caches or local git state as build sources.
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for src in BUILD_REPO.iterdir():
            if src.name in (".git", "__pycache__"):
                continue
            dst = Path(tmp) / src.name
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore)
            elif src.suffix != ".pyc":
                shutil.copy2(src, dst)
        # Remove caches leaked by earlier pushes.
        shutil.rmtree(Path(tmp) / "__pycache__", ignore_errors=True)

        run(["git", "add", "-A"], cwd=tmp)
        rc, txt = run(
            ["git", "-c", "user.name=lvareka", "-c", "user.email=lvareka@yahoo.com",
             "commit", "-m", "NER serving container build"],
            cwd=tmp,
        )
        print("commit:", rc, txt.splitlines()[-1] if txt else "")
        # Sources may already be identical; that is not an error.
        if rc != 0 and "nothing to commit" not in txt:
            sys.exit("commit failed")

        rc, txt = run(["git", "push", "origin", "HEAD:main"], cwd=tmp, redact=redact)
        print(txt[:800])
        if rc != 0:
            sys.exit(1)
    print("PUSH_OK")


if __name__ == "__main__":
    main()
