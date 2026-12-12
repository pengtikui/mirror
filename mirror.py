"""Copy explicitly tagged public images to one Alibaba Cloud ACR namespace."""

import argparse
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


NAME = re.compile(r"[a-z0-9]+(?:(?:[.]|__?|-+)[a-z0-9]+)*")
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9-]+")
TAG = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}")


def parse_images(lines):
    # Validate the entire list before making any registry requests.
    plan = {}
    for number, line in enumerate(lines, 1):
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        path, _, tag = fields[0].rpartition(":")
        if len(fields) > 2 or not TAG.fullmatch(tag):
            raise ValueError(f"images.txt 第 {number} 行需要明确的镜像标签和可选的目标仓库名")

        parts = path.split("/")
        registry = parts.pop(0) if len(parts) > 1 and "." in parts[0] else "docker.io"
        if registry == "docker.io" and len(parts) == 1:
            parts.insert(0, "library")
        name = fields[1] if len(fields) == 2 else parts[-1]
        if not HOST.fullmatch(registry) or not all(NAME.fullmatch(p) for p in [*parts, name]):
            raise ValueError(f"images.txt 第 {number} 行的镜像地址或目标仓库名无效")

        target = f"{name}:{tag}"
        if target in plan:
            raise ValueError(f"images.txt 第 {number} 行的目标 {target} 重复，请指定不同的仓库名")
        plan[target] = f"{registry}/{'/'.join(parts)}:{tag}"
    return plan


def sync(plan):
    keys = ("ACR_REGISTRY", "ACR_NAMESPACE", "ACR_USERNAME", "ACR_PASSWORD")
    missing = [key for key in keys if not os.environ.get(key)]
    if missing:
        raise ValueError("缺少 GitHub Actions 配置项 " + ", ".join(missing))
    registry, namespace, username, password = (os.environ[key] for key in keys)
    if not HOST.fullmatch(registry) or not registry.endswith(".aliyuncs.com"):
        raise ValueError("ACR_REGISTRY 需要填写阿里云 ACR 域名，不含协议和路径")
    if not NAME.fullmatch(namespace):
        raise ValueError("ACR_NAMESPACE 需要填写单个命名空间")

    failed = []
    with TemporaryDirectory() as tmp:
        auth = str(Path(tmp) / "auth.json")
        env = {k: v for k, v in os.environ.items() if k not in keys}
        subprocess.run(
            ["skopeo", "login", "--authfile", auth, "--username", username,
             "--password-stdin", registry],
            input=password, text=True, check=True, env=env,
        )
        for target, source in plan.items():
            destination = f"{registry}/{namespace}/{target}"
            print(f"{source} -> {destination}")
            result = subprocess.run(
                ["skopeo", "copy", "--all", "--retry-times", "3",
                 "--src-no-creds", "--dest-authfile", auth,
                 f"docker://{source}", f"docker://{destination}"],
                env=env,
            )
            if result.returncode:
                failed.append(source)
    if failed:
        raise SystemExit("同步失败的镜像 " + ", ".join(failed))
    print(f"已同步 {len(plan)} 个镜像")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="仅校验白名单并预览映射")
    args = parser.parse_args()
    plan = parse_images(Path("images.txt").read_text(encoding="utf-8").splitlines())
    if not plan:
        print("白名单为空，跳过同步。")
    elif args.dry_run:
        for target, source in plan.items():
            print(f"{source} -> <ACR_REGISTRY>/<ACR_NAMESPACE>/{target}")
    else:
        sync(plan)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
