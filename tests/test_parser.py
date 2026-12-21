"""Offline tests for utils.validate_tool_call parser hardening."""

from utils import validate_tool_call


def test_rejects_unclosed_thinking_block():
    text = '<thinking>draft {"tool": "read_file", "parameters": {"file_path": "a.py"}}'
    assert validate_tool_call(text, allowed_tools={"read_file"}) is None


def test_rejects_unknown_tool_with_whitelist():
    text = '{"tool": "fake_tool", "parameters": {}}'
    assert validate_tool_call(text, allowed_tools={"read_file", "list_dir"}) is None


def test_preserves_commas_and_braces_inside_strings():
    text = '{"tool": "write_file", "parameters": {"file_path": "x.txt", "content": "a, }"}}'
    parsed = validate_tool_call(text, allowed_tools={"write_file"})
    assert parsed is not None
    assert parsed["tool"] == "write_file"
    assert parsed["parameters"]["content"] == "a, }"


def test_repairs_trailing_commas_outside_strings():
    text = '```json\n{"tool": "read_file", "parameters": {"file_path": "x.txt",},}\n```'
    parsed = validate_tool_call(text, allowed_tools={"read_file"})
    assert parsed is not None
    assert parsed["tool"] == "read_file"
    assert parsed["parameters"]["file_path"] == "x.txt"


def test_accepts_closed_thinking_before_fenced_tool_json():
    text = (
        '<thinking>Need to inspect file.</thinking>\n'
        '```json\n{"tool": "read_file", "parameters": {"file_path": "main.py"}}\n```'
    )
    parsed = validate_tool_call(text, allowed_tools={"read_file"})
    assert parsed is not None and parsed["tool"] == "read_file"
