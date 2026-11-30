"""Explicit adapter contract; importing this module never contacts a service.

The existing production agent is not automatically attached to this new store.
An adapter loads a revision, applies it, then acknowledges that revision.
"""
from contextlib import closing
import time
from .config import dump, text
from .store import Store


class RuntimeBridge:
    def __init__(self, directory, instance_id):
        self.store = Store(directory)
        self.instance_id = text(instance_id, 100, "运行端标识", True)

    def read_config(self):
        return self.store.snapshot()

    def acknowledge(self, revision, capabilities=None, activity="idle"):
        snap = self.store.snapshot()
        if type(revision) is not int or revision != snap["revision"]:
            raise ValueError("只能确认实际已读取且仍有效的配置版本")
        if activity not in {"idle", "chatting", "browsing", "searching", "paused", "error"}:
            raise ValueError("运行状态不支持")
        capabilities = capabilities or {}
        if not isinstance(capabilities, dict) or len(capabilities)>30 or any(type(v) is not bool for v in capabilities.values()):
            raise ValueError("能力状态需要是布尔值映射")
        for name in capabilities:
            text(name, 100, "能力名称", True)
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT INTO runtime VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen,revision=excluded.revision,status=excluded.status",
                       (self.instance_id, time.time(), revision, dump({"activity": activity, "capabilities": capabilities})))

    def rules_for(self, snapshot, scope):
        if scope not in {"private", "group"}:
            raise ValueError("会话范围不正确")
        # Equal priorities retain the user's saved order. Permissions live in the adapter.
        return sorted([r for r in snapshot["config"]["rules"] if r["enabled"] and r["scope"] in {"all", scope}],
                      key=lambda r: -r["priority"])

    def event(self, event_id, kind, title, body="", url="", at=None):
        from urllib.parse import urlsplit
        for value, limit, label in ((event_id, 200, "事件编号"), (kind, 100, "事件类型"), (title, 500, "事件标题")):
            text(value, limit, label, True)
        text(body, 50000, "事件详情")
        if url and (urlsplit(url).scheme not in {"http", "https"} or not urlsplit(url).hostname or urlsplit(url).username or urlsplit(url).password):
            raise ValueError("来源链接需要是 HTTP(S) 地址")
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?)", (event_id, kind, title, body, url, time.time() if at is None else at))

    def record_usage(self, request_id, kind, cost_micro, at=None):
        text(request_id, 200, "请求编号", True)
        text(kind, 100, "费用类型", True)
        if type(cost_micro) is not int or cost_micro < 0:
            raise ValueError("费用需要是非负整数微元")
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO usage VALUES(?,?,?,?)", (request_id, kind, cost_micro, time.time() if at is None else at))

    def memory(self, record_id, subject, content, source):
        for value, maximum, label in ((record_id, 200, "记忆编号"), (subject, 200, "记忆主体"), (content, 8000, "记忆内容"), (source, 500, "记忆来源")):
            text(value, maximum, label, True)
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT INTO memories VALUES(?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET subject=excluded.subject,content=excluded.content,source=excluded.source,updated=excluded.updated",
                       (record_id, subject, content, source, time.time()))

    def interest(self, record_id, topic, reason, source):
        for value, maximum, label in ((record_id, 200, "兴趣编号"), (topic, 300, "兴趣主题"), (reason, 4000, "兴趣原因"), (source, 500, "兴趣来源")):
            text(value, maximum, label, True)
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT INTO interests VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET topic=excluded.topic,reason=excluded.reason,source=excluded.source,updated=excluded.updated",
                       (record_id, topic, reason, source, time.time()))
