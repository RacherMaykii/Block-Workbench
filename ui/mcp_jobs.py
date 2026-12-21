"""GUI-owned, grant-scoped analysis jobs over detached, published plugin data."""
from uuid import uuid4

from core.mcp_contract import Denied, TOKEN, tool
from core.mcp_schema import detached, matches


CONTROLS = {
    "get_plugin_task": tool("get_plugin_task", "Read analysis status, progress and result.", {"task_id":TOKEN}),
    "cancel_plugin_task": tool("cancel_plugin_task", "Request cooperative cancellation.", {"task_id":TOKEN}),
    "list_plugin_tasks": tool("list_plugin_tasks", "List the last 16 analysis jobs in this grant."),
}


class AnalysisJobs:
    def __init__(self, tools):
        self.tools = tools
        self.history = {}
        self.active = None
        self.notify = None

    def clear(self):
        if self.active and "cancel" in self.active:
            self.active["cancel"]()
        self.active = None
        self.history.clear()

    def current(self, job):
        plugin, key = job["plugin"], job["key"]
        return (job["epoch"] == self.tools.epoch and job["context"] == self.tools.context()
                and plugin.generations.get(key) is job["generation"]
                and plugin in self.tools.plugins() and self.tools.permitted(plugin, "task"))

    def cancel_stale(self):
        if self.active and not self.current(self.active) and "cancel" in self.active:
            self.active["cancel"]()

    def control(self, name, args):
        if name == "list_plugin_tasks":
            return {"items":[{k:v for k,v in j["report"].items() if k!="result"}
                             for j in self.history.values() if self.current(j)]}
        job = self.history.get(args["task_id"])
        if not job or not self.current(job):
            raise Denied("任务不存在或快照已失效。")
        if name == "cancel_plugin_task":
            if job is not self.active:
                raise Denied("任务已结束。")
            job["report"]["status"] = "cancelling"
            job["cancel"]()
        return detached(job["report"])

    def start(self, plugin, key, args):
        if self.active or plugin.tasks.busy:
            raise Denied("插件正在执行任务。")
        spec = plugin.extensions[key]
        payload = detached(plugin.entries[key][2])
        token = uuid4().hex
        report = dict(task_id=token, tool=key, status="running", progress=0)
        job = dict(plugin=plugin, key=key, generation=plugin.generations[key], epoch=self.tools.epoch,
                   context=self.tools.context(), report=report)
        self.active = self.history[token] = job
        if len(self.history)>16:
            self.history.pop(next(iter(self.history)))

        def work(task):
            result = spec["worker"](task,detached(args),payload)
            task.checkpoint()
            if not matches(result, spec["result"]):
                raise ValueError("MCP 任务结果结构无效。")
            return detached(result,128*1024)

        def finish(status, result=None):
            if self.active is not job:
                return
            self.active = None
            if not self.current(job):
                self.history.pop(token,None)
                return
            report.update(status=status)
            if status=="completed":
                report.update(progress=100,result=result)
            elif status=="failed":
                report["error"] = "插件分析失败，请检查插件日志。"
            if self.notify:
                self.notify(key,status)

        try:
            job["cancel"] = plugin.tasks.run("MCP · " + key, work, on_done=lambda v:finish("completed",v),
                on_error=lambda _:finish("failed"), on_cancel=lambda:finish("cancelled"),
                on_progress=lambda value:report.update(progress=value))
        except Exception:
            self.active = None
            self.history.pop(token,None)
            raise Denied("无法启动插件任务。") from None
        return dict(report)
