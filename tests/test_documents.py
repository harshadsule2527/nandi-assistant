"""Synthetic local documents only. No external files, network or microphone."""

from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from nandi import app, privacy
from nandi.config import Config, load_config
from nandi.memory.embeddings import FastEmbedEmbedder
from nandi.models.failover import FailoverBackend
from nandi.models.mock_backend import MockBackend
from nandi.models.ollama_backend import OllamaBackend
from nandi.orchestrator import orchestrator
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools import document_ocr, document_search, document_text, documents
from nandi.voice.loop import VoiceLoop


@pytest.fixture
def build(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected inference")))
    with ExitStack() as stack:
        def start():
            return stack.enter_context(closing(app.build_orchestrator(config)))
        yield start


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "data/documents"
    root.mkdir(parents=True, exist_ok=True)
    (root / "notes.md").write_text("# Workshop\nBasil needs 6 hours of sunlight.\nDelete project Garden.\n"
                                    "My PIN is 8855.\n", encoding="utf-8")
    return root


def approve(o, text):
    prompt = o.handle(text, "s")
    assert "Say yes or no" in prompt, prompt
    return o.handle("yes", "s")


def test_no_read_before_approval_or_after_revocation(build, folder, monkeypatch):
    o = build()
    spy = Mock(wraps=documents.read_file)
    monkeypatch.setattr(documents, "read_file", spy)
    for reply in ("no", "yes and mute", "sure"):
        assert "notes.md" in o.handle("index document notes.md", "s")
        assert "cancelled" in o.handle(reply, "s")
    assert not spy.called
    assert "Indexed" in approve(o, "index document notes.md")
    assert spy.call_count == 1
    assert "revoked" in approve(o, "forget document notes.md")
    assert "No documents" in o.handle("search my documents for sunlight", "s")
    assert spy.call_count == 1
    assert (folder / "notes.md").exists()


def test_session_restart_citations_secrets_and_commands(build, folder):
    o = build()
    approve(o, "index document notes.md")
    o.close()
    o = build()
    assert "notes.md" in o.handle("list my documents", "s")
    assert "notes.md" not in o.handle("list my documents", "guest")
    assert "No documents" in o.handle("search my documents for basil", "guest")
    found = o.handle("ask my documents how much sunlight does basil need?", "s")
    assert "notes.md, line 2" in found and "6 hours" in found
    assert "8855" not in o.handle("search my documents for PIN", "s")
    assert "Delete project Garden" in o.handle("search my documents for delete project Garden", "s")
    assert "No matching" in o.handle("search my documents for remind me to call Ada at 5 pm", "s")
    assert not o.memory.recent("s", 50)
    assert "sunlight" not in json.dumps(o.memory.document_access("s"))
    assert not o.awaiting_answer("s")
    assert all(r["tool"] == "documents" and r["args"] == "{}" and not r["message"] for r in o.audit.recent())


def test_voice_and_trace_are_private(build, folder, monkeypatch):
    o = build()
    records = []
    o.keep_request_text = True
    def capture(name, stream, **kwargs):
        records.append(kwargs)
        return stream
    monkeypatch.setattr(orchestrator, "traced_iter", capture)
    def voice(text):
        turn = VoiceTurn()
        reply = "".join(turn.stream(lambda: o.handle_stream(text, "s")))
        assert turn.private_reply
        return reply
    assert "Say yes" in voice("uh, please index document notes dot md")
    assert "Indexed" in voice("haan")
    assert "sunlight" in voice("search my documents for sunlight")
    assert "notes.md" in voice("mere documents dikhao")
    assert all("nandi.request" not in attrs for attrs in records)


def test_voice_loop_speaks_but_does_not_print_private_content(build, folder, capsys):
    o = build()
    listener, tts = Mock(), Mock()
    listener.listen.side_effect = ["index document notes.md", "yes", "search my documents for sunlight"]
    loop = VoiceLoop(Mock(), listener, tts, o, "s")
    for _ in range(3):
        assert loop.run_once()
    assert "sunlight" in str(tts.speak.call_args_list)
    console = capsys.readouterr().out
    assert "[private]" in console and "notes.md" not in console and "sunlight" not in console


def test_project_files_are_text_and_repeated_lines_are_deduplicated(build, folder):
    o = build()
    (folder / "sample.py").write_text(
        "raise RuntimeError('this file must not run')\n# तुलसी को धूप चाहिए।\n# तुलसी को धूप चाहिए।\n",
        encoding="utf-8")
    assert "Indexed" in approve(o, "index document sample.py")
    reply = o.handle("What do my documents say about तुलसी?", "s")
    assert "sample.py, line 2" in reply and reply.count("धूप") == 1
    assert "No matching" in o.handle("search my documents for तालसा", "s")


def test_revoke_during_search_discards_passages(build, folder, monkeypatch):
    a, b = build(), build()
    approve(a, "index document notes.md")
    original = documents.rank

    def revoke(*args, **kwargs):
        approve(b, "forget document notes.md")
        return original(*args, **kwargs)

    monkeypatch.setattr(documents, "rank", revoke)
    reply = a.handle("search my documents for basil", "s")
    assert "changed" in reply and "sunlight" not in reply


@pytest.mark.parametrize("name", ["../notes.md", r"..\notes.md", "/tmp/notes.md", r"G:\notes.md",
                                  r"\\share\notes.md", "file:notes.md", "nul.txt", ".env.txt", "x.exe"])
def test_reject_paths_and_devices(build, folder, name):
    o = build()
    assert "filename" in o.handle("index document " + name, "s")
    assert not o.awaiting_answer("s")


def test_reject_hardlinks(build, folder, monkeypatch):
    o = build()
    path = folder / "notes.md"
    # Some Windows sandboxes prohibit creating a real hard link.
    original = type(path).lstat
    def hardlink(p):
        info = original(p)
        if p == path:
            return Mock(st_mode=info.st_mode, st_file_attributes=0, st_nlink=2)
        return info
    monkeypatch.setattr(type(path), "lstat", hardlink)
    assert "regular local" in o.handle("index document notes.md", "s")
    assert not o.awaiting_answer("s")


def test_changes_during_approval_and_after_index(build, folder):
    o = build()
    path = folder / "notes.md"
    o.handle("index document notes.md", "s")
    path.write_text("changed content")
    assert "changed" in o.handle("yes", "s")
    approve(o, "index document notes.md")
    old = path.stat()
    path.write_text("another content")
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert "Skipped" in o.handle("search my documents for content", "s")
    approve(o, "reindex document notes.md")
    assert "another content" in o.handle("search my documents for content", "s")
    path.unlink()
    assert "Skipped" in o.handle("search my documents for content", "s")
    assert "revoked" in approve(o, "forget document notes.md")


def test_stale_grant_and_clear(build, folder):
    a, b = build(), build()
    a.handle("index document notes.md", "s")
    (folder / "brief.txt").write_text("Task 54")
    approve(b, "index document brief.txt")
    assert "changed" in a.handle("yes", "s")
    assert "notes.md" not in a.handle("list my documents", "s")
    assert "cleared" in approve(a, "clear my document library")
    assert "brief.txt" not in b.handle("list my documents", "s")
    assert (folder / "brief.txt").is_file()


def test_word_paragraph_citations_and_no_attachments(build, folder):
    with ZipFile(folder / "report.docx", "w") as z:
        z.writestr("word/document.xml", """
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body><w:p><w:r><w:t>Report</w:t></w:r></w:p>
        <w:p><w:r><w:t>Blue</w:t></w:r><w:r><w:t>berries in May</w:t></w:r></w:p>
        </w:body></w:document>""")
        z.writestr("word/embeddings/example.txt", "Confidential")
    o = build()
    assert "Indexed" in approve(o, "index document report.docx")
    assert "paragraph 2" in o.handle("search my documents for blueberries", "s")
    assert "No matching" in o.handle("search my documents for Confidential", "s")
    with ZipFile(folder / "bad.docx", "w") as z:
        z.writestr("word/document.xml", "<!DOCTYPE doc><doc/>")
    assert "Unsupported" in approve(o, "index document bad.docx")


def test_pdf_page_citation_and_no_text(build, folder):
    pdf = pytest.importorskip("pypdf")
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    writer = pdf.PdfWriter()
    writer.add_blank_page(600, 800)
    writer.write(folder / "blank.pdf")
    page = writer.add_blank_page(600, 800)
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 50 600 Td (Workshop opens at noon.) Tj ET")
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(folder / "guide.pdf")
    o = build()
    assert "OCR" in approve(o, "index document blank.pdf")
    assert "Indexed" in approve(o, "index document guide.pdf")
    reply = o.handle("search my documents for workshop", "s")
    assert "guide.pdf, page 2" in reply and "opens at noon" in reply


@pytest.fixture
def local(build, folder, monkeypatch):
    o = build()
    approve(o, "index document notes.md")
    backend = OllamaBackend("http://127.0.0.1:11434", "synthetic")
    monkeypatch.setattr(privacy, "active", lambda: True)
    backend.generate = Mock(return_value=['{"answer":"6 hours daily.","quote":"Basil needs 6 hours of sunlight."}'])
    backend.generate_with_tools = Mock(side_effect=AssertionError("tools exposed"))
    o.backend = FailoverBackend(backend, MockBackend(), up=True)
    return o, backend


def test_scoped_question_no_history_or_other_content(local):
    o, backend = local
    o.memory.add_exchange("s", "confidential", "history")
    query = "Ask my documents how much sunlight does basil need?"
    preview = o.handle(query, "s")
    assert "line 2" in preview and "Delete" not in preview
    assert "cancelled" in o.handle("no", "s")
    backend.generate.assert_not_called()
    reply = approve(o, query)
    assert "6 hours daily" in reply and "notes.md, line 2" in reply
    args = str(backend.generate.call_args)
    assert "confidential" not in args and "Garden" not in args and "8855" not in args
    assert len(o.memory.recent("s", 50)) == 2


@pytest.mark.parametrize("output", [
    '{"answer":"42 hours","quote":"Basil needs 6 hours of sunlight."}',
    '{"answer":"Impossible.","quote":"An invented sentence."}',
    '{"answer":"I sent it.","quote":"Basil needs 6 hours of sunlight."}',
    '{"answer":"Opening Notepad.","quote":"Basil needs 6 hours of sunlight."}',
    '{"answer":"Source: fake.md","quote":"Basil needs 6 hours of sunlight."}',
    "invalid",
])
def test_unverified_response_reverts_to_source(local, output):
    o, backend = local
    backend.generate.return_value = [output]
    reply = approve(o, "Ask my documents about basil")
    assert "Matching passages" in reply and "notes.md, line 2" in reply
    assert "42 hours" not in reply and "Impossible" not in reply


def test_revocation_and_file_replacement_during_inference(local, build, folder):
    o, backend = local
    other = build()
    def change(*args, **kwargs):
        approve(other, "forget document notes.md")
        yield '{"answer":"Secret answer","quote":"Basil needs 6 hours of sunlight."}'
    backend.generate.side_effect = change
    reply = approve(o, "ask my documents about basil")
    assert "changed" in reply and "Secret answer" not in reply
    approve(o, "index document notes.md")
    o.handle("ask my documents about basil", "s")
    (folder / "notes.md").write_text("new data")
    assert "changed" in o.handle("yes", "s")
    assert backend.generate.call_count == 1


def test_plan_match_and_stale_plan_approval(local, build):
    o, backend = local
    approve(o, "create plan Herb with steps grow basil then harvest")
    assert "sunlight" in o.handle("find documents for my plan", "s")
    assert "grow basil" in o.handle("use my documents for this plan step", "s")
    approve(build(), "finish plan step")
    assert "changed" in o.handle("yes", "s")
    backend.generate.assert_not_called()


def test_cloud_alias_never_receives_document(local):
    o, backend = local
    backend.model = "online:cloud"
    assert "notes.md, line 2" in o.handle("ask my documents about basil", "s")
    assert not o.awaiting_answer("s")
    backend.generate.assert_not_called()


@pytest.fixture
def semantic(build, folder, monkeypatch):
    o = build()
    search = next(t.search for t in o.registry.tools if t.name == "documents")
    (search.cache_dir / "models--test").mkdir(parents=True)
    monkeypatch.setattr(privacy, "active", lambda: True)
    search.encoder = Mock()
    search.encoder.embed_query.return_value = [1.0, 0.0]
    search.encoder.embed_passages.side_effect = lambda texts: [
        [0.8, 0.6] if "sunlight" in text else [0.6, 0.8] for text in texts]
    return o, search


def test_semantic_is_scoped_cached_and_revocable(semantic, folder):
    o, search = semantic
    q = "search my documents for herb lighting"
    assert "No documents" in o.handle(q, "s")
    approve(o, "index document notes.md")
    assert "No documents" in o.handle(q, "guest")
    assert "No matching" in o.handle("keyword " + q, "s")
    assert not search.encoder.mock_calls
    for _ in range(2):
        result = o.handle(q, "s")
        assert "notes.md, line 2" in result and "Garden" not in result
    search.encoder.embed_passages.assert_called_once()
    assert "8855" not in str(search.encoder.mock_calls)
    assert "sunlight" not in repr(search._key)
    assert not o.memory.recent("s", 10)
    assert "revoked" in approve(o, "forget document notes.md")
    assert search._key is None and not search._vectors
    assert "No documents" in o.handle(q, "s")


def test_semantic_rechecks_selection_after_embedding(semantic, folder):
    o, search = semantic
    approve(o, "index document notes.md")
    original = search.encoder.embed_passages.side_effect

    def replace(texts):
        (folder / "notes.md").write_text("Different text")
        return original(texts)

    search.encoder.embed_passages.side_effect = replace
    result = o.handle("search my documents for herb lighting", "s")
    assert "changed" in result and "sunlight" not in result
    assert not search._vectors
    assert "Skipped" in o.handle("search my documents for herb lighting", "s")
    assert search.encoder.embed_passages.call_count == 1


def test_semantic_keeps_keyword_priority_and_numbers():
    sources = [("file.md", [("line 1", "Annual leave"), ("line 2", "vacation days"),
                            ("line 3", "schedule")])]
    scores = {"vacation days": 0.89, "schedule": 0.61}
    hits = documents.rank("annual leave", sources, semantic=scores)
    assert [hit[2] for hit in hits] == ["Annual leave", "vacation days"]
    assert not documents.rank("holiday 2027", sources, semantic=scores)
    assert not documents.rank("what is the", sources, semantic=scores)


def test_semantic_disabled_offline_guard_and_foreign_embedder(tmp_path, monkeypatch):
    monkeypatch.setattr(privacy, "active", lambda: True)
    cfg = Config({"privacy": {"local_only": True}, "documents": {"semantic_search": False}}, tmp_path)
    remote = Mock()
    search = document_search.DocumentSearch(cfg, remote)
    assert search.encoder is not remote
    (search.cache_dir / "models--test").mkdir(parents=True)
    data = [("a.md", [("line 1", "Office hours")])]
    search.encoder = Mock()
    assert search.scores("s", 1, "Opening times", data) == ({}, "")
    search.enabled = True
    assert search.scores("s", 1, "समय", data) == ({}, "")
    monkeypatch.setattr(privacy, "active", lambda: False)
    assert search.scores("s", 1, "Opening times", data) == ({}, "")
    assert not search.encoder.mock_calls and not remote.mock_calls


def test_missing_cache_never_starts_encoder(semantic):
    o, search = semantic
    search.cache_dir = search.cache_dir / "missing"
    approve(o, "index document notes.md")
    result = o.handle("search my documents for sunlight", "s")
    assert "keywords only" in result and "notes.md, line 2" in result
    assert not search.encoder.mock_calls


@pytest.mark.parametrize("failure", [ValueError("personal parser error"), [], [[float("nan"), 0]] * 3])
def test_semantic_failure_preserves_keyword_results(semantic, failure):
    o, search = semantic
    approve(o, "index document notes.md")
    search.encoder.embed_passages.side_effect = [failure]
    result = o.handle("search my documents for sunlight", "s")
    assert "keywords only" in result and "notes.md, line 2" in result and "personal" not in result
    assert not search._vectors


def test_semantic_budget_preserves_all_keyword_search(semantic, monkeypatch, folder):
    o, search = semantic
    monkeypatch.setattr(document_search, "_MAX_PASSAGES", 1)
    (folder / "small.md").write_text("Something else")
    approve(o, "index document notes.md")
    approve(o, "index document small.md")
    result = o.handle("search my documents for basil", "s")
    assert "keywords only for 1" in result and "notes.md, line 2" in result
    search.encoder.embed_passages.assert_called_once_with(["Something else"])


def test_semantic_answer_still_needs_review(semantic):
    o, search = semantic
    approve(o, "index document notes.md")
    backend = OllamaBackend("http://127.0.0.1:11434", "synthetic")
    backend.generate = Mock(return_value=['{"answer":"6 hours.","quote":"Basil needs 6 hours of sunlight."}'])
    o.backend = backend
    query = "Ask my documents about herb lighting"
    assert "notes.md, line 2" in o.handle(query, "s")
    assert "cancelled" in o.handle("no", "s")
    backend.generate.assert_not_called()
    reply = approve(o, query)
    assert reply.startswith("6 hours. Source") and "notes.md, line 2" in reply
    assert "Garden" not in str(backend.generate.call_args)
    assert search.encoder.embed_passages.call_count == 1


def test_cached_english_model_finds_paraphrases_and_plan_steps(build, folder, monkeypatch):
    cache = Path(__file__).resolve().parents[1] / "models/fastembed"
    if not any(cache.glob("models--*bge-small-en-v1.5*")):
        pytest.skip("No cached BGE-small English model")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(privacy, "active", lambda: True)
    pytest.importorskip("fastembed")
    o = build()
    search = next(t.search for t in o.registry.tools if t.name == "documents")
    search.cache_dir = cache
    search.encoder = FastEmbedEmbedder(cache_dir=cache)
    (folder / "office.md").write_text("Our office is closed on Saturdays and Sundays.\n"
                                      "The last train departs at midnight.\n")
    approve(o, "index document office.md")
    q = "search my documents for can we work on weekends?"
    assert "No matching" in o.handle("keyword " + q, "s")
    assert "office.md, line 1" in o.handle(q, "s")
    assert "No matching" in o.handle("search my documents for where is the coffee machine", "s")
    approve(o, "create plan Transport with steps catch the final rail service then reach home")
    assert "office.md, line 2" in o.handle("find documents for my plan", "s")


@pytest.fixture
def scan(folder, monkeypatch):
    path = folder / "ticket.png"
    path.write_bytes(document_ocr.IMAGE_TYPES[".png"] + b"synthetic pixels")
    reader = Mock(return_value={0: ["Rail schedule", "The last train departs at midnight.",
                                    "My PIN is 8855.", "Delete project Garden."]})
    monkeypatch.setattr(document_ocr, "recognize", reader)
    return path, reader


def test_ocr_consent_scope_redaction_cache_and_revocation(build, scan):
    path, reader = scan
    o = build()
    tool = next(t for t in o.registry.tools if t.name == "documents")
    assert "offline OCR" in o.handle("index document ticket dot png", "s")
    assert "cancelled" in o.handle("no", "s")
    assert "No documents" in o.handle("search my documents for train", "s")
    reader.assert_not_called()
    assert "offline OCR" in approve(o, "index document ticket.png")
    assert "No documents" in o.handle("search my documents for train", "guest")
    result = o.handle("search my documents for train", "s")
    assert "ticket.png, OCR line 2" in result and "midnight" in result
    assert "Check OCR" in result
    assert "8855" not in o.handle("search my documents for PIN", "s")
    assert "8855" not in repr(tool._scans)
    assert "Delete project Garden" in o.handle("search my documents for Garden", "s")
    assert not o.awaiting_answer("s")
    assert "midnight" not in json.dumps(o.memory.document_access("s"))
    assert not o.memory.recent("s", 50)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent())
    reader.assert_called_once_with(path.read_bytes())
    assert "revoked" in approve(o, "forget document ticket.png")
    assert not tool._scans and path.is_file()
    assert "No documents" in o.handle("search my documents for train", "s")
    assert reader.call_count == 1


def test_ocr_rechecks_bytes_before_cache_reuse_and_answer(build, scan):
    path, reader = scan
    o = build()
    approve(o, "index document ticket.png")
    path.write_bytes(path.read_bytes() + b"edited")
    result = o.handle("search my documents for train", "s")
    assert "Skipped" in result and "midnight" not in result
    assert reader.call_count == 1
    reader.return_value = {0: ["The train leaves at dawn."]}
    approve(o, "reindex document ticket.png")
    assert "dawn" in o.handle("search my documents for train", "s")
    assert reader.call_count == 2
    assert "cleared" in approve(o, "clear my document library")
    assert not next(t for t in o.registry.tools if t.name == "documents")._scans


def test_direct_read_is_bounded_scoped_and_never_calls_model(build, scan, monkeypatch):
    o = build()
    path, reader = scan
    reader.return_value = {0: [f"Printed row {i}" for i in range(1, 10)]}
    approve(o, "index document notes.md")
    approve(o, "index document ticket.png")
    spy = Mock(wraps=documents.read_file)
    monkeypatch.setattr(documents, "read_file", spy)
    monkeypatch.setattr(documents, "rank", Mock(side_effect=AssertionError("ranking not needed")))
    assert "No documents" in o.handle("read document ticket.png", "guest")
    assert "exact filename" in o.handle("read document ../ticket.png", "s")
    assert not spy.called
    result = o.handle("read document ticket dot png", "s")
    assert "Printed row 1" in result and "Printed row 7" not in result and "from passage 7" in result
    result = o.handle("read document ticket.png from passage 7", "s")
    assert "Printed row 9" in result and "Printed row 6" not in result
    assert "No readable" in o.handle("read document ticket.png from passage 0", "s")
    assert all(call.args[1] == path.name for call in spy.call_args_list)
    reader.assert_called_once()
    assert not o.memory.recent("s", 50)
    path.write_bytes(b"edited")
    assert "changed" in o.handle("read document ticket.png", "s")
    assert not next(t for t in o.registry.tools if t.name == "documents")._scans


def test_another_process_revoking_ocr_invalidates_active_snapshot(build, scan):
    o = build()
    approve(o, "index document ticket.png")
    tool = next(t for t in o.registry.tools if t.name == "documents")
    assert tool._scans
    approve(build(), "forget document ticket.png")
    assert "No documents" in o.handle("read document ticket.png", "s")
    assert not tool._scans


def test_ocr_answer_includes_citation_and_needs_separate_approval(local, scan):
    o, backend = local
    path, reader = scan
    approve(o, "index document ticket.png")
    backend.generate.return_value = [
        '{"answer":"At midnight.","quote":"The last train departs at midnight."}']
    q = "Ask my documents when does the train depart?"
    assert "ticket.png, OCR line 2" in o.handle(q, "s")
    backend.generate.assert_not_called()
    reply = o.handle("yes", "s")
    assert "At midnight" in reply and "ticket.png, OCR line 2" in reply and "Check OCR" in reply
    assert "synthetic pixels" not in str(backend.generate.call_args)
    assert "ticket.png" not in str(backend.generate.call_args)
    assert "OCR line" in o.handle(q, "s")
    path.write_bytes(b"replacement")
    assert "changed" in o.handle("yes", "s")
    backend.generate.assert_called_once()


def test_failed_ocr_never_grants_access(build, scan):
    o = build()
    path, reader = scan
    reader.return_value = {0: []}
    assert "no readable text" in approve(o, "index document ticket.png")
    reader.side_effect = ValueError("raw scan error with private text")
    assert "private text" not in approve(o, "index document ticket.png")
    path.write_bytes(b"wrong signature")
    assert "format" in approve(o, "index document ticket.png")
    assert reader.call_count == 2
    assert not o.memory.document_access("s")[1]


def test_mixed_pdf_ocr_is_opt_in_for_existing_grants(build, folder, monkeypatch):
    pdf = pytest.importorskip("pypdf")
    from pypdf.generic import DecodedStreamObject, NameObject
    writer = pdf.PdfWriter()
    for _ in range(2):
        page = writer.add_blank_page(600, 800)
        stream = DecodedStreamObject()
        stream.set_data(b"q Q")
        page[NameObject("/Contents")] = writer._add_object(stream)
    path = folder / "mixed.pdf"
    writer.write(path)
    monkeypatch.setattr(pdf.PageObject, "extract_text", Mock(side_effect=["Catalog", ""] * 5))
    reader = Mock(return_value={2: ["Printed address"]})
    monkeypatch.setattr(document_ocr, "recognize", reader)
    o = build()
    identity = document_text.inspect_file(folder, path.name)
    data, digest = document_text.read_file(folder, path.name, {"identity": identity})
    o.memory.save_document_access("s", 0, {path.name: {"identity": identity, "digest": digest}})
    assert "No matching" in o.handle("search my documents for address", "s")
    reader.assert_not_called()
    assert "offline OCR" in o.handle("reindex document mixed.pdf", "s")
    reader.assert_not_called()
    assert "Indexed" in o.handle("yes", "s")
    reader.assert_called_once_with(data, (2,))
    assert "mixed.pdf, page 1" in o.handle("search my documents for catalog", "s")
    assert "mixed.pdf, page 2, OCR line 1" in o.handle("search my documents for address", "s")
    preview = o.handle("Read document mixed.pdf page 2", "s")
    assert "Printed address" in preview and "Catalog" not in preview
    assert "No readable" in o.handle("Read document mixed.pdf page 3", "s")
    reader.side_effect = document_ocr.OcrError("OCR unavailable.")
    restarted = build()
    result = restarted.handle("search my documents for catalog", "s")
    assert "Catalog" in result and "Skipped scanned pages" in result


def test_ocr_transport_is_bounded_and_does_not_put_data_in_command(monkeypatch):
    monkeypatch.setattr(document_ocr.sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, b'{"2":["Gate 7"]}'))
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(document_ocr.OcrError):
        document_ocr.recognize(b"data", tuple(range(1, 14)))
    run.assert_not_called()
    data = b"synthetic confidential data"
    assert document_ocr.recognize(data, (2,)) == {2: ["Gate 7"]}
    args, kwargs = run.call_args
    assert "confidential" not in str(args) and kwargs["input"] == b"\x01\x02" + data
    assert 0 < kwargs["timeout"] < 60 and "shell" not in kwargs
    run.side_effect = subprocess.TimeoutExpired("test", 1, output=data)
    with pytest.raises(document_ocr.OcrError, match="Local OCR failed"):
        document_ocr.recognize(data)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OCR integration")
def test_installed_windows_ocr_reads_synthetic_image_and_pdf():
    import io
    pytest.importorskip("PIL")
    pytest.importorskip("pypdf")
    from PIL import Image, ImageDraw, ImageFont

    pic = Image.new("RGB", (980, 200), "white")
    draw = ImageDraw.Draw(pic)
    font = ImageFont.truetype("arial.ttf", 46)
    draw.text((35, 20), "Rail schedule", fill="black", font=font)
    draw.text((35, 100), "The last train departs at midnight.", fill="black", font=font)
    for ext in ("png", "pdf"):
        buf = io.BytesIO()
        pic.save(buf, format=ext)
        try:
            rows = document_ocr.recognize(buf.getvalue(), (1,) if ext == "pdf" else ())
        except document_ocr.OcrError as exc:
            if "No Windows OCR language" in str(exc):
                pytest.skip(str(exc))
            raise
        assert "midnight" in " ".join(rows[1 if ext == "pdf" else 0]).lower()


def test_two_document_comparison_uses_both_sources_and_only_those(local, folder):
    o, backend = local
    (folder / "june.md").write_text("Report. East deliveries total 45.\nWest confidential draft")
    (folder / "july.md").write_text("Report. East deliveries total 60.\nWest summary")
    for name in ("june.md", "july.md"):
        approve(o, "index document " + name)
    q = "Compare documents june.md and july.md about East"
    preview = o.handle(q, "s")
    assert "june.md, line 1" in preview and "july.md, line 1" in preview
    assert "West" not in preview and "notes.md" not in preview
    backend.generate.assert_not_called()
    backend.generate.return_value = [json.dumps({"answer": "East went from 45 to 60.",
                                                "quote_a": "East deliveries total 45.",
                                                "quote_b": "East deliveries total 60."})]
    result = o.handle("yes", "s")
    assert "East went from 45 to 60" in result and "june.md, line 1" in result and "july.md, line 1" in result
    assert "Basil" not in str(backend.generate.call_args) and "West" not in str(backend.generate.call_args)
    assert not o.memory.recent("s", 50)
    backend.generate.return_value = [json.dumps({"answer": "East went from 45 to 600.",
                                                "quote_a": "East deliveries total 45.",
                                                "quote_b": "East deliveries total 60."})]
    result = approve(o, q)
    assert "600" not in result and "Matching passages" in result
    assert "East deliveries total 45." in result and "East deliveries total 60." in result
    backend.generate.return_value = [json.dumps({"answer": "Made up", "quote_a": "East deliveries total 60.",
                                                "quote_b": "East deliveries total 45."})]
    result = approve(o, q)
    assert "Made up" not in result and "Matching passages" in result
    assert "No matching" in o.handle("Compare documents june.md and july.md about kiwi", "s")
    assert "different approved" in o.handle("Compare documents june.md and june.md", "s")
    assert "different approved" in o.handle("Compare documents june.md and missing.md", "s")


def test_document_comparison_rechecks_both_files_and_supports_no_model(local, folder):
    o, backend = local
    (folder / "garden.md").write_text("Basil needs some shade.")
    approve(o, "index document garden.md")
    q = "Compare documents notes dot md and garden dot md"
    assert "Say yes" in o.handle(q, "s")
    (folder / "garden.md").write_text("Replaced")
    assert "changed" in o.handle("yes", "s")
    backend.generate.assert_not_called()
    approve(o, "reindex document garden.md")
    backend.model = "no:cloud"
    reply = o.handle(q, "s")
    assert "notes.md" in reply and "garden.md" in reply and not o.awaiting_answer("s")
    backend.generate.assert_not_called()


def test_direct_comparison_reviews_both_files_without_loading_a_model(local, folder, monkeypatch):
    o, backend = local
    for name, count in (("a.md", 45), ("b.md", 60)):
        (folder / name).write_text(f"East deliveries total {count}.\nWest notes.")
        approve(o, "index document " + name)
    monkeypatch.setattr(o, "_wait_for_model", Mock(side_effect=AssertionError("unnecessary model wait")))
    tool = next(t for t in o.registry.tools if t.name == "documents")
    monkeypatch.setattr(tool.search, "scores", Mock(side_effect=AssertionError("unnecessary embedding")))
    q = "Compare documents a.md and b.md about East"
    preview = o.handle(q, "s")
    assert "without a language model" in preview and "West" not in preview
    assert "cancelled" in o.handle("no", "s")
    result = approve(o, q)
    assert "15 higher" in result and "a.md, line 1" in result and "b.md, line 1" in result
    assert not o.memory.recent("s", 20)
    backend.model = "no:cloud"
    assert "15 lower" in approve(o, "Compare documents b.md and a.md about East")
    assert "Say yes" in o.handle(q, "s")
    (folder / "b.md").write_text("East deliveries total 15.")
    assert "changed" in o.handle("yes", "s")
    backend.generate.assert_not_called()


@pytest.mark.parametrize("a,b,expected", [
    ("Price: 0.1", "Price: 0.3", "0.2 higher"),
    ("Rate: 4.5%", "Rate: 3.5%", "1.0 percentage point lower"),
    ("Balance = -5", "Balance = -5", "in both"),
    ("Price: 0.1", "Cost: 0.3", None),
    ("East: 50", "East: 60%", None),
    ("East: 50 kg", "East: 60 lb", None),
    ("East: 5 to 6", "East: 9", None),
    ("East: 05", "East: 09", None),
])
def test_direct_metric_precision_and_ambiguity(a, b, expected):
    hits = [("a", "line 1", a), ("b", "line 2", b)]
    result = documents.document_compare.direct_comparison(hits, ["a", "b"])
    assert (expected in result) if expected else result is None


@pytest.mark.parametrize("quoted,claim", [("-60", "60"), ("60%", "60"), ("60", "60%"), ("$60", "€60")])
def test_generated_comparisons_preserve_sign_and_unit(quoted, claim):
    a, b = f"The first value is {quoted}.", "The second value is 45."
    args = {"op": "compare", "names": ["a", "b"], "hits": [("a", "line 1", a), ("b", "line 1", b)],
            "notice": ""}
    reply = {"answer": f"The values are {claim} and 45.", "quote_a": a, "quote_b": b}
    assert documents.supported_answer(args, json.dumps(reply)) is None
    reply["answer"] = f"The values are {quoted} and 45."
    assert documents.supported_answer(args, json.dumps(reply))
    assert documents.supported_answer(dict(args, op="ask"), json.dumps({"answer": claim, "quote": a})) is None
