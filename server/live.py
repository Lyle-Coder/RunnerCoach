# -*- coding: utf-8 -*-
"""进程内事件总线：谁改了小组，谁在听。

为什么不用 Redis / MQ
--------------------
服务是一条 systemd 进程、几十个用户、单机。引入一个消息中间件意味着多一个
要装、要监控、要备份的东西，而它解决的问题（跨进程投递）在这里不存在。

代价要写清楚：**多进程部署就不能用**（那会漏事件）。真要横向扩，第一步是
把这里换成「库里加一张 events 表 + 轮询」，而不是直接上 Redis。

三个必须处理好的细节
--------------------
1. **慢消费者**：某个客户端网络卡住，队列会堆。满了就置 `overflow`，
   SSE 那边发一条 `resync` 让前端整页重取——比慢慢补 200 条增量更靠谱。
2. **断线重连**：每个频道留最近 32 条事件（环形），客户端带
   `Last-Event-ID` 回来时能补上断线期间漏掉的。
3. **心跳**：SSE 长连接会被代理/手机网络按空闲时间掐断，SSE 处理器每 20 秒
   写一行注释。这里不管心跳，只管事件。
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque

MAX_RING = 32
# 单个订阅者的队列深度：32 条足够覆盖一次「一波人同时上报」，
# 再多说明这个客户端已经不看了，让它 resync 更省。
MAX_QUEUE = 32


class Sub:
    """一个订阅者。`overflow` 由 publish 置位，SSE 处理器看到就发 resync。"""

    __slots__ = ("channel", "q", "overflow", "closed")

    def __init__(self, channel: str):
        self.channel = channel
        self.q: queue.Queue = queue.Queue(maxsize=MAX_QUEUE)
        self.overflow = False
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _Chan:
    __slots__ = ("subs", "seq", "ring")

    def __init__(self):
        self.subs: set[Sub] = set()
        self.seq = 0
        self.ring: deque = deque(maxlen=MAX_RING)


class Broker:
    def __init__(self, ring: int = MAX_RING):
        self._lock = threading.Lock()
        self._ring_size = ring
        self._ch: dict[str, _Chan] = {}

    def _chan(self, channel: str) -> _Chan:
        ch = self._ch.get(channel)
        if ch is None:
            ch = _Chan()
            ch.ring = deque(maxlen=self._ring_size)
            self._ch[channel] = ch
        return ch

    def publish(self, channel: str, event: dict) -> int:
        """发一条事件，返回投出去的订阅者数（0 说明没人在看，正常）。"""
        with self._lock:
            ch = self._chan(channel)
            ch.seq += 1
            ev = {"id": ch.seq, "at": int(time.time()), **event}
            ch.ring.append(ev)
            subs = list(ch.subs)
        for sub in subs:
            if sub.closed:
                continue
            try:
                sub.q.put_nowait(ev)
            except queue.Full:
                sub.overflow = True
        return len(subs)

    def listen(self, channel: str) -> Sub:
        """订阅。调用方负责 `sub.close()`（SSE 处理器用 try/finally）。"""
        sub = Sub(channel)
        with self._lock:
            self._chan(channel).subs.add(sub)
        return sub

    def forget(self, sub: Sub) -> None:
        sub.close()
        with self._lock:
            ch = self._ch.get(sub.channel)
            if ch:
                ch.subs.discard(sub)
                # 频道空了就丢掉：`_ch` 不能随「进过多少组」无限长
                if not ch.subs and not ch.ring:
                    self._ch.pop(sub.channel, None)

    def since(self, channel: str, last_id: int) -> list[dict] | None:
        """断线重连补发。**补不全时返回 None**，让调用方改发 resync。

        `None` 和 `[]` 是两件事：`[]` 是「你没有漏任何东西」，`None` 是
        「你漏的已经滚出缓冲区了，我不知道漏了多少」。
        """
        with self._lock:
            ch = self._ch.get(channel)
            if not ch or last_id >= ch.seq:
                return []
            oldest = ch.ring[0]["id"] if ch.ring else ch.seq + 1
            if last_id + 1 < oldest:
                return None
            return [e for e in ch.ring if e["id"] > last_id]

    def stats(self) -> dict:
        with self._lock:
            return {
                "channels": len(self._ch),
                "subs": sum(len(c.subs) for c in self._ch.values()),
                "seq": {k: v.seq for k, v in self._ch.items()},
            }

    def reset(self) -> None:
        """测试用：把所有订阅者踢掉、清空频道。"""
        with self._lock:
            for ch in self._ch.values():
                for sub in list(ch.subs):
                    sub.close()
                    try:
                        sub.q.put_nowait({"id": -1, "t": "bye"})
                    except queue.Full:
                        pass
            self._ch.clear()


broker = Broker()


def group_channel(gid: int) -> str:
    return f"g:{int(gid)}"


def publish_group(gid: int, what: str, **extra) -> int:
    """往小组频道发一条变更。

    `what` 是「变了什么」，前端据此决定重取哪一块：
    - `board`：有人上报了日汇总（榜单/周成绩）
    - `feed`：新动态 / 评论
    - `challenge`：赛事变化
    - `member`：成员进出、改名、共享开关
    """
    return broker.publish(group_channel(gid), {"t": what, **extra})
