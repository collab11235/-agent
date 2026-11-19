"""Submit originals from the desktop client's selected attachments."""
import argparse
import asyncio
import json
import os
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .mcp_server import UPLOAD_LIMIT, origin, submit


def read_selected(paths: list[Path]) -> list:
    if not 1 <= len(paths) <= 60:
        raise ValueError("每批请选择 1 至 60 份附件。")
    files = []
    seen = set()
    names = set()
    total = 0
    for path in paths:
        if not path.is_absolute() or path.anchor.startswith(("//", "\\\\")):
            raise ValueError("需要本轮附件的本机绝对路径。")
        suffix = path.suffix.lower()
        if suffix not in {".docx", ".pdf"} or path.is_symlink() or not path.is_file():
            raise ValueError(f"无法读取 PDF 或 DOCX 附件：{path.name}")
        resolved = path.resolve(strict=True)
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.anchor.startswith(("//", "\\\\")):
            raise ValueError("请选择本机附件。")
        with path.open("rb") as stream:
            data = stream.read(UPLOAD_LIMIT + 1)
        total += len(data)
        if not data or len(data) > UPLOAD_LIMIT or total > 200 * 1024 * 1024:
            raise ValueError("附件不能为空，单份上限 20 MiB，每批上限 200 MiB。")
        if suffix == ".pdf" and not data.startswith(b"%PDF-"):
            raise ValueError(f"附件缺少 PDF 文件头：{path.name}")
        if suffix == ".docx":
            try:
                with ZipFile(BytesIO(data)) as archive:
                    archive.getinfo("word/document.xml")
            except (BadZipFile, KeyError):
                raise ValueError(f"附件不是有效的 Word 文档：{path.name}") from None
        name = path.name
        serial = 1
        while name.casefold() in names:
            serial += 1
            name = f"{path.stem} ({serial}){path.suffix}"
        names.add(name.casefold())
        files.append(("files", (name, data)))
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按当前岗位提交 WorkBuddy 本轮拖入的附件")
    parser.add_argument("--url", required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--focus", default="")
    parser.add_argument("attachments", type=Path, nargs="+")
    args = parser.parse_args()
    os.environ["HOPEWISE_LOCAL_URL"] = args.url
    try:
        origin()
        files = read_selected(args.attachments)
        result = asyncio.run(submit(args.job, files, {}, args.focus, source_label="WorkBuddy 本轮附件"))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False))
