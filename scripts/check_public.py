"""Check staged blobs, never print matched secrets. Run in a Git checkout."""
import hashlib
from pathlib import PurePosixPath
import re
import subprocess
import sys

DENY = {"data","models","assets",".venv","node_modules","target","dist","logs",
        ".gradle","backups",".ssh",".aws","__pycache__","appdata","build","trash"}
PRIVATE = re.compile(r"(?i)\.(pem|key|pfx|crt|jks|keystore|dpapi|sqlite3?|db|log|wav|mp3|mp4|gguf|onnx|safetensors|glb|vrm|exe|apk|aab|dll|zip|7z|rar)$")
SECRETS = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|gh[pousr]_[\w]{30,}|github_pat_[\w]{50,}|sk-[\w-]{24,}|AKIA[A-Z0-9]{16}|https?://[^/\s:@]+:[^/\s@]+@|(?im:^[ \t]*(?:VITE_BRIDGE_TOKEN|API_KEY|CLIENT_SECRET|PASSWORD)[ \t]*=[ \t]*['\"]?[A-Za-z0-9_/-]{12,})")
WRAPPER = "mobile/android/gradle/wrapper/gradle-wrapper.jar"


def check(name,data):
    path=PurePosixPath(name.lower())
    if (DENY.intersection(path.parts) or PRIVATE.search(name) or
            path.name in {"local.properties","bridge_token","credentials.json"} or
            (path.name.startswith(".env") and path.name!=".env.example")):
        return "private or generated path"
    if name==WRAPPER:
        if hashlib.sha256(data).hexdigest()!="2db75c40782f5e8ba1fc278a5574bab070adccb2d21ca5a6e5ed840888448046":
            return "unexpected Gradle wrapper"
        return None
    if len(data)>2_000_000:
        return "oversize file"
    if b"\0" in data:
        if not (name.startswith("frontend/src-tauri/icons/") and path.suffix in {".ico",".png",".icns"}):
            return "unreviewed binary"
    elif SECRETS.search(data):
        return "possible credential"


def main():
    rows=subprocess.check_output(["git","ls-files","--stage","-z"]).split(b"\0")[:-1]
    with subprocess.Popen(["git","cat-file","--batch"],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        errors=0
        for row in rows:
            header,filename=row.split(b"\t",1)
            mode,oid,stage=header.split()
            if mode not in (b"100644",b"100755") or stage!=b"0":
                raise SystemExit("Only regular, resolved files are allowed")
            proc.stdin.write(oid+b"\n")
            proc.stdin.flush()
            size=int(proc.stdout.readline().split()[2])
            body=proc.stdout.read(size)
            if proc.stdout.read(1)!=b"\n":
                raise RuntimeError("Git blob read failed")
            name=filename.decode()
            reason=check(name,body)
            if reason:
                print(f"{name} - {reason}")
                errors+=1
        proc.stdin.close()
    print(f"Checked {len(rows)} staged files, {errors} findings")
    return int(bool(errors or not rows or proc.returncode))


if __name__=="__main__":
    sys.exit(main())
