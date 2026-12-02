"""从 .env.example 生成本地 .env，并为所有 <请替换> 占位生成随机密码。"""
from __future__ import annotations

import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    target = ROOT / ".env"
    if target.exists():
        print(".env 已存在，跳过")
        return
    admin_pwd = secrets.token_urlsafe(12)
    lines: list[str] = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith(("MOCK_ADMIN_PASSWORD=", "ADMIN_PASSWORD=")):
            line = line.split("=", 1)[0] + "=" + admin_pwd  # 靶场与工具箱共用同一个本地随机密码
        elif "<请替换>" in line:
            line = line.replace("<请替换>", secrets.token_urlsafe(12))
        lines.append(line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("已生成 .env（密码为随机值，仅本地使用）")


if __name__ == "__main__":
    main()
