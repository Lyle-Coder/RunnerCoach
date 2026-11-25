# -*- coding: utf-8 -*-
"""SSE：把小组的变化推给正在看的人。

    GET /api/v1/live?gid=12
    Accept: text/event-stream

为什么是 SSE 不是 WebSocket
---------------------------
只需要服务端 → 客户端的单向通知（写操作仍走普通 POST）。SSE 就是一个不结束
的 HTTP 响应：不用握手、不用心跳协议、穿 Caddy 和手机代理最稳，断线浏览器自己
重连还带 `Last-Event-ID`。WebSocket 在这里多出来的能力（双向）我们不用。

一个连接一个线程
----------------
`ThreadingHTTPServer` 每个连接一个线程，SSE 会长期占住。几十个用户、几百个
连接还能撑住；真到上万连接，第一步是把这里改成 asyncio 或独立的推送服务，
而不是把线程数调大。

事件格式（前端 `EventSource` 直接能读）：

    id: 7
    event: board
    data: {"id":7,"t":"board","by":3,"alias":"老王"}
    (空行)
"""
from __future__ import annotations

import json
import queue

import live as bus

HEARTBEAT_S = 20


def _write(handler, text: str) -> None:
    try:
        handler.wfile.write(text.encode("utf-8"))
        flush = getattr(handler.wfile, "flush", None)
        if flush:
            flush()
    except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
        raise _Gone()


class _Gone(Exception):
    """对端走了。不是错误，是这个连接的正常结束。"""


def _sse(ev: dict) -> str:
    t = str(ev.get("t") or "change")
    data = json.dumps({k: v for k, v in ev.items() if k != "id"},
                      ensure_ascii=False)
    return f"id: {ev.get('id', 0)}\nevent: {t}\ndata: {data}\n\n"


def stream(handler, me, gid: int, last_id: int = 0) -> None:
    """把连接挂住，一直推这个组的事件，直到对端断开。"""
    import groups

    # 先验成员身份：不是组员不该拿到任何组内事件，也不该占住一个线程
    groups.api_get(me, int(gid))       # 非成员会抛 GroupError，由调用方转 403

    sub = bus.broker.listen(bus.group_channel(gid))
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache, no-transform")
        handler.send_header("Connection", "keep-alive")
        # nginx 会缓冲上游，SSE 就变成「攒一堆再吐」；这条对 Caddy 无害
        handler.send_header("X-Accel-Buffering", "no")
        handler.end_headers()
        handler.close_connection = False

        _write(handler, "retry: 3000\n\n")
        # 先补断线期间漏掉的
        missed = bus.broker.since(bus.group_channel(gid), int(last_id or 0))
        if missed is None:
            _write(handler, "event: resync\ndata: {}\n\n")
        else:
            for ev in missed:
                _write(handler, _sse(ev))
        _write(handler, ": connected\n\n")

        while True:
            if sub.overflow:
                # 队列堆了：说明这个客户端跟不上。让它整页重取，别慢慢追。
                sub.overflow = False
                _write(handler, "event: resync\ndata: {}\n\n")
            try:
                ev = sub.q.get(timeout=HEARTBEAT_S)
            except queue.Empty:
                _write(handler, ": ping\n\n")
                continue
            if ev.get("t") == "bye" and ev.get("id") == -1:
                return
            _write(handler, _sse(ev))
    except _Gone:
        return
    finally:
        bus.broker.forget(sub)
