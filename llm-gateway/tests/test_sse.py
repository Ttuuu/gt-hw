"""SSE 编码器 6 项测试矩阵 + 拆包/粘包恢复（1.3 章 15 页 TC01-TC06）。"""
from __future__ import annotations

from app.domain.run_event import EventType, RunEvent
from app.services.sse import SSEParser, encode_heartbeat, encode_sse, parse_sse


def ev(seq: int, text: str = "你好") -> RunEvent:
    return RunEvent(run_id="r1", seq=seq, type=EventType.TEXT_DELTA, data={"delta": text})


def test_tc01_unicode_roundtrip():
    e = ev(1, "中文 Unicode 往返 不丢字")
    parsed = parse_sse(encode_sse(e).decode("utf-8"))
    assert parsed[0].data["delta"] == "中文 Unicode 往返 不丢字"


def test_tc02_newline_inside_payload():
    e = ev(2, "line1\nline2\nline3")
    parsed = parse_sse(encode_sse(e).decode("utf-8"))
    assert parsed[0].data["delta"] == "line1\nline2\nline3"


def test_tc03_quotes_and_backslash():
    e = ev(3, '他说 "你好" \\ path')
    parsed = parse_sse(encode_sse(e).decode("utf-8"))
    assert parsed[0].data["delta"] == '他说 "你好" \\ path'


def test_tc04_empty_delta_does_not_drift_seq():
    e = ev(4, "")
    raw = encode_sse(e).decode("utf-8")
    assert "id: 4" in raw
    parsed = parse_sse(raw)
    assert parsed[0].seq == 4
    assert parsed[0].data["delta"] == ""


def test_tc05_large_payload_over_64kb():
    big = "x" * (64 * 1024 + 100)
    e = ev(5, big)
    parsed = parse_sse(encode_sse(e).decode("utf-8"))
    assert len(parsed[0].data["delta"]) == len(big)


def test_tc06_split_and_glue_recovery():
    raw = encode_sse(ev(6, "拆包")) + encode_sse(ev(7, "粘包"))
    parser = SSEParser()
    mid = len(raw) // 2
    events = parser.feed_bytes(raw[:mid])
    events += parser.feed_bytes(raw[mid:])
    assert [e.seq for e in events] == [6, 7]
    assert [e.data["delta"] for e in events] == ["拆包", "粘包"]


def test_byte_by_byte_feed():
    raw = encode_sse(ev(8, "逐字节"))
    parser = SSEParser()
    events: list[RunEvent] = []
    for b in raw:
        events.extend(parser.feed_bytes(bytes([b])))
    assert [e.seq for e in events] == [8]
    assert events[0].data["delta"] == "逐字节"


def test_heartbeat_is_comment_not_event():
    raw = encode_heartbeat()
    assert b": heartbeat" in raw
    assert parse_sse(raw.decode("utf-8")) == []


def test_terminal_event_roundtrip():
    e = RunEvent(run_id="r1", seq=9, type=EventType.RUN_COMPLETED, data={"usage": {"total": 3}})
    parsed = parse_sse(encode_sse(e).decode("utf-8"))
    assert parsed[0].type == EventType.RUN_COMPLETED
    assert parsed[0].data["usage"]["total"] == 3


def test_all_event_types_roundtrip():
    for t in sorted(EventType.ALL):
        e = RunEvent(run_id="r1", seq=0, type=t, data={})
        parsed = parse_sse(encode_sse(e).decode("utf-8"))
        assert parsed[0].type == t
