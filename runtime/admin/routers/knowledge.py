"""Admin routes for local knowledge bases, documents, and BM25 search."""

from __future__ import annotations

import logging
import shutil
from typing import Any

from fastapi import (
    APIRouter,
    File,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse

from runtime.admin.routers.deps import (
    MAX_KB_DOC_BYTES,
    KBCreateRequest,
    KBDocUpdateRequest,
    KBSearchRequest,
    KBUpdateRequest,
    _get_kb_retriever,
    _kb_abs_dir,
    _reload_kb_index,
    check_admin_access,
)
from runtime.admin.security import api_error
from runtime.db.store import (
    ALLOWED_KB_EXTENSIONS,
    AssetInUseError,
    validate_safe_filename,
)

logger = logging.getLogger(__name__)


def register_knowledge_routes(admin_router: APIRouter, state: Any) -> None:
    @admin_router.get("/knowledge-bases")
    def admin_list_kbs(request: Request) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        return JSONResponse({"knowledge_bases": state.store.list_knowledge_bases()})

    @admin_router.post("/knowledge-bases")
    def admin_create_kb(request: Request, body: KBCreateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            kb = state.store.create_knowledge_base(
                name=body.name,
                description=body.description,
                top_k=body.top_k,
                is_enabled=body.is_enabled,
            )
            _kb_abs_dir(state, kb)
            return JSONResponse(status_code=201, content={"knowledge_base": kb})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.put("/knowledge-bases/{kb_id}")
    def admin_update_kb(request: Request, kb_id: str, body: KBUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            kb = state.store.update_knowledge_base(
                kb_id,
                name=body.name,
                description=body.description,
                top_k=body.top_k,
                is_enabled=body.is_enabled,
            )
            return JSONResponse({"knowledge_base": kb})
        except KeyError:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        except AssetInUseError as exc:
            return api_error(409, exc.code, str(exc), extra={"roles": exc.roles})
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))

    @admin_router.delete("/knowledge-bases/{kb_id}")
    def admin_delete_kb(request: Request, kb_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        try:
            removed = state.store.delete_knowledge_base(kb_id)
            state.kb_retrievers.pop(kb_id, None)
            target = (state.data_root / "knowledge" / kb_id).resolve()
            kb_root = (state.data_root / "knowledge").resolve()
            if kb_root in target.parents and target.exists():
                shutil.rmtree(target, ignore_errors=True)
            return JSONResponse({"ok": True, "deleted": removed["id"]})
        except KeyError:
            return api_error(404, "NOT_FOUND", "知识库不存在")

    @admin_router.get("/knowledge-bases/{kb_id}/docs")
    def admin_list_kb_docs(request: Request, kb_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        kb = state.store.get_knowledge_base(kb_id)
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        return JSONResponse({"docs": state.store.list_knowledge_docs(kb_id)})

    @admin_router.post("/knowledge-bases/{kb_id}/docs")
    async def admin_upload_kb_doc(request: Request, kb_id: str, file: UploadFile = File(...)) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        kb = state.store.get_knowledge_base(kb_id)
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        try:
            safe_name = validate_safe_filename(file.filename or "", allowed_exts=ALLOWED_KB_EXTENSIONS)
        except ValueError as exc:
            return api_error(422, "INVALID_FILENAME", str(exc))

        raw = await file.read(MAX_KB_DOC_BYTES + 1)
        if not raw:
            return api_error(422, "EMPTY_FILE", "文档内容不能为空")
        if len(raw) > MAX_KB_DOC_BYTES:
            return api_error(422, "FILE_TOO_LARGE", "单文件大小不得超过 2 MiB")
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError:
            return api_error(422, "INVALID_ENCODING", "仅支持 UTF-8 编码的 .md / .txt / .json 文件")

        docs_dir = _kb_abs_dir(state, kb)
        dest = (docs_dir / safe_name).resolve()
        if dest.parent != docs_dir:
            return api_error(422, "INVALID_FILENAME", "检测到非法路径")
        dest.write_bytes(raw)
        doc = state.store.upsert_knowledge_doc(kb_id, safe_name, raw)
        _reload_kb_index(state, kb)
        return JSONResponse(status_code=201, content={"doc": doc})

    def _read_doc_impl(kb_id: str | None, doc_id: str) -> Response:
        doc = state.store.get_knowledge_doc(doc_id, kb_id=kb_id)
        if doc is None:
            return api_error(404, "NOT_FOUND", "文档不存在")
        kb = state.store.get_knowledge_base(doc["kb_id"])
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        docs_dir = _kb_abs_dir(state, kb)
        path = (docs_dir / doc["filename"]).resolve()
        if path.parent != docs_dir:
            return api_error(422, "INVALID_FILENAME", "检测到非法路径")
        content = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else ""
        return JSONResponse({"doc": {**doc, "content": content}})

    def _update_doc_impl(kb_id: str | None, doc_id: str, body: KBDocUpdateRequest) -> Response:
        doc = state.store.get_knowledge_doc(doc_id, kb_id=kb_id)
        if doc is None:
            return api_error(404, "NOT_FOUND", "文档不存在")
        kb = state.store.get_knowledge_base(doc["kb_id"])
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        target_name = body.filename or doc["filename"]
        try:
            safe_name = validate_safe_filename(target_name, allowed_exts=ALLOWED_KB_EXTENSIONS)
        except ValueError as exc:
            return api_error(422, "INVALID_FILENAME", str(exc))
        raw = body.content.encode("utf-8")
        if len(raw) > MAX_KB_DOC_BYTES:
            return api_error(422, "FILE_TOO_LARGE", "单文件大小不得超过 2 MiB")
        docs_dir = _kb_abs_dir(state, kb)
        old_path = (docs_dir / doc["filename"]).resolve()
        new_path = (docs_dir / safe_name).resolve()
        if new_path.parent != docs_dir:
            return api_error(422, "INVALID_FILENAME", "检测到非法路径")
        try:
            updated = state.store.update_knowledge_doc_meta(doc_id, filename=safe_name, raw_bytes=raw)
        except ValueError as exc:
            return api_error(422, "VALIDATION_ERROR", str(exc))
        if old_path != new_path and old_path.is_file():
            old_path.unlink(missing_ok=True)
        new_path.write_bytes(raw)
        _reload_kb_index(state, kb)
        return JSONResponse({"doc": {**updated, "content": body.content}})

    def _delete_doc_impl(kb_id: str | None, doc_id: str) -> Response:
        doc = state.store.get_knowledge_doc(doc_id, kb_id=kb_id)
        if doc is None:
            return api_error(404, "NOT_FOUND", "文档不存在")
        kb = state.store.get_knowledge_base(doc["kb_id"])
        if kb is not None:
            docs_dir = _kb_abs_dir(state, kb)
            target_path = (docs_dir / doc["filename"]).resolve()
            if target_path.parent != docs_dir:
                return api_error(422, "INVALID_FILENAME", "检测到非法路径")
            state.store.delete_knowledge_doc(doc_id)
            target_path.unlink(missing_ok=True)
            _reload_kb_index(state, kb)
        else:
            state.store.delete_knowledge_doc(doc_id)
        return JSONResponse({"ok": True})

    @admin_router.get("/knowledge-bases/{kb_id}/docs/{doc_id}")
    def admin_get_kb_doc(request: Request, kb_id: str, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _read_doc_impl(kb_id, doc_id)

    @admin_router.put("/knowledge-bases/{kb_id}/docs/{doc_id}")
    def admin_put_kb_doc(request: Request, kb_id: str, doc_id: str, body: KBDocUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _update_doc_impl(kb_id, doc_id, body)

    @admin_router.delete("/knowledge-bases/{kb_id}/docs/{doc_id}")
    def admin_del_kb_doc(request: Request, kb_id: str, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _delete_doc_impl(kb_id, doc_id)

    # Shorthand aliases per PRD §6.2
    @admin_router.get("/docs/{doc_id}")
    def admin_get_doc_alias(request: Request, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _read_doc_impl(None, doc_id)

    @admin_router.put("/docs/{doc_id}")
    def admin_put_doc_alias(request: Request, doc_id: str, body: KBDocUpdateRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _update_doc_impl(None, doc_id, body)

    @admin_router.delete("/docs/{doc_id}")
    def admin_del_doc_alias(request: Request, doc_id: str) -> Response:
        _sess, err = check_admin_access(request, state)
        return err if err is not None else _delete_doc_impl(None, doc_id)

    @admin_router.post("/knowledge-bases/{kb_id}/search")
    def admin_search_kb(request: Request, kb_id: str, body: KBSearchRequest) -> Response:
        _sess, err = check_admin_access(request, state)
        if err is not None:
            return err
        kb = state.store.get_knowledge_base(kb_id)
        if kb is None:
            return api_error(404, "NOT_FOUND", "知识库不存在")
        retriever = _get_kb_retriever(state, kb)
        hits = retriever.retrieve(body.query, top_k=body.top_k or kb["top_k"])
        return JSONResponse(
            {
                "hits": [
                    {
                        "source": h.source,
                        "title": h.title,
                        "score": h.score,
                        "content": h.content,
                    }
                    for h in hits
                ]
            }
        )
