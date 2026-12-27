
import asyncio
import fnmatch
from . import journal, file_tools
from pathlib import Path
from typing import Any, Dict, List
from .protection import check_edit, write_with_backup, trash
from .base import BaseSkill, SkillResult, SkillResultStatus
from loguru import logger


def resolve_user_path(raw_path: str) -> Path:
    """Resolve user paths and handle Windows OneDrive Desktop redirection automatically."""
    p = Path(raw_path).expanduser()
    home = Path.home()
    standard_desktop = home / "Desktop"
    onedrive_desktop = home / "OneDrive" / "Desktop"

    if not standard_desktop.exists() and onedrive_desktop.exists():
        try:
            rel = p.resolve().relative_to(standard_desktop.resolve())
            return (onedrive_desktop / rel).resolve()
        except (OSError, ValueError) as exc:
            logger.debug("Desktop redirection lookup skipped: {}", type(exc).__name__)

    return p.resolve()


def move_pairs(tool, args):
    if tool == "move_path":
        src, dst = (resolve_user_path(args[k]) for k in ("source", "destination"))
        return [(src, dst / src.name if dst.is_dir() else dst)]
    src, dst = (resolve_user_path(args[k]) for k in ("source_dir", "destination_dir"))
    return [(p, dst / p.name) for p in sorted(src.iterdir())
            if p.is_file() and not p.is_symlink()
            and fnmatch.fnmatchcase(p.name.casefold(), args["pattern"].casefold())]


class FilesSkill(BaseSkill):
    name = "files"
    description = "Manage files and folders on the local system"
    version = "0.2.0"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {"type":"function","function":{"name":"undo_last_change","parameters":{
                "type":"object","properties":{"n":{"type":"integer"}}}}},
            *file_tools.TOOLS,
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": "Write content to a file. Creates the file if it does not exist. Overwrites existing content.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Path to the file",
                            },
                            "content": {
                                "type": "string",
                                "description": "Content to write",
                            },
                            "create_dirs": {
                                "type": "boolean",
                                "description": "Create parent directories if needed",
                                "default": True,
                            },
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "delete_path",
                    "description": "Delete a file or empty folder. DANGEROUS - always confirm with user first for important paths.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Path to delete",
                            },
                            "recursive": {
                                "type": "boolean",
                                "description": "If true, delete non-empty directories recursively",
                                "default": False,
                            },
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "create_directory",
                    "description": "Create a new directory (and parents if needed).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Path of the directory to create",
                            }
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "move_path",
                    "description": "Move or rename a single file or folder.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "source": {"type": "string"},
                            "destination": {"type": "string"},
                            "overwrite": {"type":"boolean"},
                        },
                        "required": ["source", "destination"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "move_matching_files",
                    "description": "Move all files matching a glob pattern (e.g. '*.pdf') from source_dir into destination_dir.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "overwrite": {"type":"boolean"},
                            "dry_run": {"type":"boolean"},
                            "source_dir": {
                                "type": "string",
                                "description": "Directory to search in (e.g. Desktop path)",
                            },
                            "pattern": {
                                "type": "string",
                                "description": "Case-insensitive glob pattern such as '*.pdf' or '*.png'",
                            },
                            "destination_dir": {
                                "type": "string",
                                "description": "Target folder path (created automatically if missing)",
                            },
                        },
                        "required": ["source_dir", "pattern", "destination_dir"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_file_info",
                    "description": "Get size, modified time, and type of a path.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"}
                        },
                        "required": ["path"],
                    },
                },
            },
        ]

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        return await asyncio.to_thread(self._execute, tool_name, arguments)

    def _execute(self, tool_name, arguments):
        try:
            if tool_name == "undo_last_change":
                return SkillResult(status=SkillResultStatus.SUCCESS, message=journal.undo(arguments.get("n", 1)))
            if tool_name == "list_directory":
                return self._list_directory(**arguments)
            elif tool_name == "read_file":
                return self._read_file(**arguments)
            elif tool_name in ("search_files", "edit_file", "append_file"):
                args = arguments.copy()
                if tool_name == "search_files":
                    return file_tools.search(resolve_user_path(args.pop("root")), **args)
                path = resolve_user_path(args["path"])
                if tool_name == "append_file":
                    return file_tools.change(path, content=args["content"], start_line=args.get("start_line", False))
                return file_tools.change(path, args["old_text"], args["new_text"], args.get("replace_all", False))
            elif tool_name == "write_file":
                return self._write_file(
                    arguments["path"],
                    arguments["content"],
                    arguments.get("create_dirs", True),
                )
            elif tool_name == "delete_path":
                return self._delete_path(arguments["path"], arguments.get("recursive", False))
            elif tool_name == "create_directory":
                return self._create_directory(arguments["path"])
            elif tool_name in ("move_path", "move_matching_files"):
                return self._moves(tool_name, arguments)
            elif tool_name == "get_file_info":
                return self._get_file_info(arguments["path"])
            else:
                return SkillResult(status=SkillResultStatus.ERROR, message=f"Unknown tool: {tool_name}")
        except Exception as e:
            logger.exception(f"FilesSkill error in {tool_name}")
            return SkillResult(status=SkillResultStatus.ERROR, message=str(e))

    def _list_directory(self, path, **kwargs):
        return file_tools.listing(resolve_user_path(path), **kwargs)

    def _read_file(self, path, max_chars=32000, **kwargs):
        return file_tools.page(resolve_user_path(path), max_chars, **kwargs)

    def _write_file(self, path: str, content: str, create_dirs: bool = True) -> SkillResult:
        p = resolve_user_path(path)

        check_edit(p)
        if create_dirs:
            p.parent.mkdir(parents=True, exist_ok=True)

        backup = write_with_backup(p, content)

        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Written {len(content)} chars to {p}",
            data={"path": str(p), "overwrote": bool(backup), "backup_path": str(backup) if backup else None, "bytes": len(content.encode("utf-8"))},
        )

    def _delete_path(self, path: str, recursive: bool = False) -> SkillResult:
        p = resolve_user_path(path)

        if not p.exists():
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Path does not exist: {p}")

        check_edit(p)
        if p.is_file():
            kind = "file"
        elif p.is_dir():
            if not recursive and any(p.iterdir()):
                return SkillResult(status=SkillResultStatus.ERROR,
                                   message="Directory not empty. Use recursive=True to force delete.")
            kind = "directory recursively" if recursive else "empty directory"
        else:
            return SkillResult(status=SkillResultStatus.ERROR, message="Unknown path type")
        target = trash(p)
        return SkillResult(status=SkillResultStatus.SUCCESS,
                           message=f"Deleted {kind}: {p} (moved to trash)",
                           data={"trash_path": str(target)})

    def _create_directory(self, path: str) -> SkillResult:
        p = resolve_user_path(path)
        if not p.exists():
            check_edit(p)
        p.mkdir(parents=True, exist_ok=True)

        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Directory ready: {p}",
            data={"path": str(p)},
        )

    def _moves(self, tool, args):
        pairs = move_pairs(tool, args)
        dry = args.get("dry_run", False)
        overwrite = args.get("overwrite", False)
        for src, dst in pairs:
            check_edit(src)
            check_edit(dst)
            if not src.exists():
                raise ValueError(f"Source not found: {src}")
            if dst.exists() and not overwrite and not dry:
                raise ValueError(f"Destination exists: {dst}. Pass overwrite=true to replace it.")
        if not dry:
            for src, dst in pairs:
                journal.move(src, dst, overwrite)
        return SkillResult(status=SkillResultStatus.SUCCESS,
                           message=f"{'Would move' if dry else 'Moved'} {len(pairs)} file(s)",
                           data={"count":len(pairs), "files":[p.name for p,_ in pairs],
                                 "targets":[str(d) for _,d in pairs]})

    def _move_path(self, source, destination, overwrite=False):
        return self._moves("move_path", dict(source=source, destination=destination, overwrite=overwrite))

    def _move_matching_files(self, source_dir, pattern, destination_dir, overwrite=False, dry_run=False):
        return self._moves("move_matching_files", dict(source_dir=source_dir, pattern=pattern,
                           destination_dir=destination_dir, overwrite=overwrite, dry_run=dry_run))

    def _get_file_info(self, path: str) -> SkillResult:
        p = resolve_user_path(path)

        if not p.exists():
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Path not found: {p}")

        stat = p.stat()
        info = {
            "path": str(p),
            "name": p.name,
            "type": "directory" if p.is_dir() else "file",
            "size_bytes": stat.st_size,
            "modified": stat.st_mtime,
            "created": stat.st_ctime,
        }

        if p.is_file() and (archive := file_tools.model_archive(p)):
            info["archive"] = archive
        return SkillResult(status=SkillResultStatus.SUCCESS, message=f"Info for {p.name}", data=info)
